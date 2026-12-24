import base64
import hashlib
import json
import logging
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from fastapi.encoders import jsonable_encoder

from .errors import APIError, conflict, missing
from .gateways import Storage
from .models import (
    Conversation,
    ConversationInput,
    Document,
    Job,
    Message,
    Page,
    Question,
)


log = logging.getLogger("pixelrag_api")


def digest(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def encoded(value) -> str:
    return json.dumps(jsonable_encoder(value), separators=(",", ":"))


def cursor_encode(owner: UUID, query: str, row) -> str:
    return base64.urlsafe_b64encode(
        encoded([owner, query, row["created_at"], row["id"]]).encode()
    ).decode()


def cursor_decode(value: str | None, owner: UUID, query: str):
    if value is None:
        return None, None
    try:
        data = json.loads(base64.urlsafe_b64decode(value))
        if len(data) != 4 or data[:2] != [str(owner), query]:
            raise ValueError()
        return datetime.fromisoformat(data[2]), UUID(data[3])
    except (ValueError, TypeError, KeyError, IndexError):
        raise APIError(400, "invalid_request", "Invalid pagination cursor.") from None


class Repository:
    def __init__(
        self, pool: asyncpg.Pool, build_timeout: int = 3600, max_attempts: int = 3
    ):
        self.pool = pool
        self.build_timeout = build_timeout
        self.max_attempts = max_attempts

    async def get(self, owner: UUID, table: str, identity: UUID, conn=None, lock=False):
        if table not in {"documents", "conversations"}:
            raise ValueError("Invalid table")
        db = conn or self.pool
        row = await db.fetchrow(
            f"select * from public.{table} where owner_id=$1 and id=$2"
            + (" for update" if lock else ""),
            owner,
            identity,
        )
        if row is None:
            raise missing()
        return row

    async def reserve(
        self, owner: UUID, operation: str, key: UUID, request_hash: str, resources: dict
    ):
        # Expiry can remove a terminal row between an insert's conflict check and
        # the locked replay read. Retry the reservation, never assume ownership or
        # perform the operation without a newly inserted reservation.
        for _ in range(3):
            async with self.pool.acquire() as conn, conn.transaction():
                inserted = await conn.fetchrow(
                    """insert into public.idempotency_requests
                    (owner_id,operation,key,request_sha256,resource_ids) values($1,$2,$3,$4,$5::jsonb)
                    on conflict(owner_id,operation,key) do nothing returning id""",
                    owner,
                    operation,
                    key,
                    request_hash,
                    encoded(resources),
                )
                if inserted:
                    return None
                row = await conn.fetchrow(
                    """select * from public.idempotency_requests
                    where owner_id=$1 and operation=$2 and key=$3 for update""",
                    owner,
                    operation,
                    key,
                )
                if row is None:
                    continue
                if row["request_sha256"] != request_hash:
                    raise conflict("Idempotency key was used with a different request.")
                if row["status"] == "in_progress":
                    raise conflict("This request is still in progress.")
                body = json.loads(row["response_body"])
                if row["response_status"] >= 400:
                    error = body["error"]
                    raise APIError(
                        row["response_status"],
                        error["code"],
                        error["message"],
                        error.get("retryable", False),
                    )
                return body
        raise APIError(409, "conflict", "The request changed concurrently. Retry with the same idempotency key.", True)

    async def finish(
        self, owner: UUID, operation: str, key: UUID, body: Any, status: int,
        resources: dict[str, Any], conn=None,
    ) -> bool:
        identity_field = {"upload_document": "document_id", "create_message": "assistant_id"}[operation]
        if not resources.get(identity_field):
            raise ValueError("Missing reserved resource identity")
        finished = await (conn or self.pool).fetchval(
            """update public.idempotency_requests
            set status=$4,response_body=$5::jsonb,response_status=$6
            where owner_id=$1 and operation=$2 and key=$3 and status='in_progress'
            and resource_ids @> $7::jsonb returning id""",
            owner,
            operation,
            key,
            "completed" if status < 400 else "failed",
            encoded(body),
            status,
            encoded(resources),
        )
        return finished is not None

    async def list_rows(
        self,
        owner: UUID,
        table: str,
        cursor: str | None,
        limit: int,
        conversation: UUID | None = None,
    ) -> dict:
        if table not in {"documents", "conversations", "messages"}:
            raise ValueError("Invalid table")
        query = table + (":" + str(conversation) if conversation else "")
        stamp, identity = cursor_decode(cursor, owner, query)
        ascending = table == "messages"
        comparison, order = (">", "asc") if ascending else ("<", "desc")
        sql = f"""select * from public.{table} where owner_id=$1
            and ($2::timestamptz is null or (created_at,id) {comparison} ($2,$3::uuid))"""
        args = [owner, stamp, identity]
        if conversation:
            await self.get(owner, "conversations", conversation)
            sql += " and conversation_id=$4"
            args.append(conversation)
        sql += f" order by created_at {order},id {order} limit ${len(args) + 1}"
        args.append(limit + 1)
        rows = await self.pool.fetch(sql, *args)
        page = rows[:limit]
        result = []
        for row in page:
            if table == "documents":
                result.append(Document.model_validate(dict(row)))
            elif table == "conversations":
                result.append(await self.conversation(owner, row["id"], row=row))
            else:
                result.append(await self.message(owner, row["id"], row=row))
        return {
            "items": result,
            "next_cursor": cursor_encode(owner, query, page[-1])
            if len(rows) > limit
            else None,
        }

    async def document(self, owner: UUID, identity: UUID) -> Document:
        return Document.model_validate(
            dict(await self.get(owner, "documents", identity))
        )

    async def rename(
        self, owner: UUID, table: str, identity: UUID, title: str
    ) -> Document | Conversation:
        async with self.pool.acquire() as conn, conn.transaction():
            row = await self.get(owner, table, identity, conn, True)
            if table == "documents" and row["status"] == "deleting":
                raise missing()
            await conn.execute(
                f"update public.{table} set title=$3 where owner_id=$1 and id=$2",
                owner,
                identity,
                title,
            )
        return await (
            self.document(owner, identity)
            if table == "documents"
            else self.conversation(owner, identity)
        )

    async def create_document(
        self,
        owner: UUID,
        identity: UUID,
        title: str,
        filename: str,
        size: int,
        sha: str,
        key: UUID,
        quota: int,
    ) -> dict:
        async with self.pool.acquire() as conn, conn.transaction():
            reservation = await conn.fetchrow(
                """select status,resource_ids from public.idempotency_requests
                where owner_id=$1 and operation='upload_document' and key=$2 for update""",
                owner,
                key,
            )
            if (not reservation or reservation["status"] != "in_progress"
                    or json.loads(reservation["resource_ids"]).get("document_id") != str(identity)):
                # Reconciliation owns this same row while purging a stale upload.
                # A late request cannot publish a document after its reservation lost authority.
                raise APIError(502, "storage_unavailable",
                               "The upload was interrupted. Submit a new request.", True)
            # Serialize quota checks for the same owner, including concurrent uploads.
            await conn.execute(
                "select pg_advisory_xact_lock(hashtextextended($1,0))", str(owner)
            )
            used = await conn.fetchval(
                "select coalesce(sum(byte_size),0) from public.documents where owner_id=$1",
                owner,
            )
            if used + size > quota:
                raise APIError(
                    413, "quota_exceeded", "Document storage quota exceeded."
                )
            await conn.execute(
                """insert into public.documents(id,owner_id,title,filename,byte_size,sha256,storage_path)
                values($1,$2,$3,$4,$5,$6,$7)""",
                identity,
                owner,
                title,
                filename,
                size,
                sha,
                f"{owner}/{identity}/original.pdf",
            )
            job = await self.enqueue(conn, owner, identity)
            result = {
                "document": Document.model_validate(
                    dict(await self.get(owner, "documents", identity, conn))
                ),
                "job": Job.model_validate(dict(job)),
            }
            if not await self.finish(owner, "upload_document", key, result, 202, {"document_id": identity}, conn):
                raise conflict("The upload is no longer active.")
            return result

    async def retry(self, owner: UUID, identity: UUID) -> dict:
        async with self.pool.acquire() as conn, conn.transaction():
            doc = await self.get(owner, "documents", identity, conn, True)
            job = await conn.fetchrow(
                """select * from public.processing_jobs where owner_id=$1 and document_id=$2
                and kind='ingest' and status in ('queued','rendering','embedding','indexing')""",
                owner,
                identity,
            )
            if not job:
                if doc["status"] != "failed":
                    raise conflict()
                job = await self.enqueue(conn, owner, identity)
                doc = await self.get(owner, "documents", identity, conn)
            return {
                "document": Document.model_validate(dict(doc)),
                "job": Job.model_validate(dict(job)),
            }

    async def delete_document(self, owner: UUID, identity: UUID) -> Document:
        async with self.pool.acquire() as conn, conn.transaction():
            doc = await self.get(owner, "documents", identity, conn, True)
            return await self._delete_document_locked(conn, doc, owner, identity)

    async def schedule_account_deletion(
        self, owner: UUID, identity: UUID, failed_delete_id: UUID | None
    ) -> bool:
        async with self.pool.acquire() as conn, conn.transaction():
            doc = await conn.fetchrow(
                "select * from public.documents where owner_id=$1 and id=$2 for update",
                owner, identity,
            )
            if doc is None or (doc["status"] == "deleting") != (failed_delete_id is not None):
                return False
            if failed_delete_id is not None:
                latest = await conn.fetchval(
                    """select id from (
                        select id, status, attempt, available_at
                        from public.processing_jobs where owner_id=$1 and document_id=$2 and kind='delete'
                        order by created_at desc,id desc limit 1
                    ) last_delete where status='failed' and attempt>0 and available_at<=clock_timestamp()
                    and not exists (
                        select from public.processing_jobs where owner_id=$1 and document_id=$2
                        and kind='delete' and status in ('queued','rendering','embedding','indexing')
                    )""",
                    owner, identity,
                )
                if latest != failed_delete_id:
                    return False
            await self._delete_document_locked(conn, doc, owner, identity)
            return True

    async def _delete_document_locked(
        self, conn: asyncpg.Connection, doc: asyncpg.Record, owner: UUID, identity: UUID
    ) -> Document:
        delay = 0
        if doc["status"] != "deleting":
            running = await conn.fetchval(
                """select exists(select 1 from public.processing_jobs
                where owner_id=$1 and document_id=$2 and kind='ingest' and attempt>0
                and status<>'completed' and updated_at>now()-make_interval(secs=>$3))""",
                owner,
                identity,
                self.build_timeout + 60,
            )
            await conn.execute(
                """update public.processing_jobs set status='failed',finished_at=now(),
                error_code='DOCUMENT_DELETED',lease_token=null,lease_expires_at=null
                where owner_id=$1 and document_id=$2 and status in ('queued','rendering','embedding','indexing')""",
                owner,
                identity,
            )
            doc = await conn.fetchrow(
                "update public.documents set status='deleting',error_code=null where owner_id=$1 and id=$2 returning *",
                owner,
                identity,
            )
            # A cancelled/timed-out call can leave remote work running even
            # after its job requeued or failed. Recent attempts retain grace.
            delay = self.build_timeout + 60 if running else 0
        elif await conn.fetchval(
            """select exists(select 1 from public.processing_jobs
            where owner_id=$1 and document_id=$2 and kind='delete'
            and status in ('queued','rendering','embedding','indexing'))""",
            owner,
            identity,
        ):
            # Repeated deletion must not replace an active lease or its grace period.
            return Document.model_validate(dict(doc))
        else:
            # A terminal cleanup failure must remain recoverable through the
            # existing DELETE operation, without direct database intervention.
            doc = await conn.fetchrow(
                "update public.documents set error_code=null where owner_id=$1 and id=$2 returning *",
                owner,
                identity,
            )
        await conn.execute(
            """insert into public.processing_jobs(owner_id,document_id,kind,available_at,max_attempts)
            values($1,$2,'delete',now()+make_interval(secs=>$3),$4)""",
            owner,
            identity,
            delay,
            self.max_attempts,
        )
        # The cleanup job may remove this row as soon as the transaction
        # commits. Return the accepted state captured under its document lock.
        return Document.model_validate(dict(doc))

    async def enqueue(
        self, conn: asyncpg.Connection, owner: UUID, identity: UUID
    ) -> asyncpg.Record:
        job = await conn.fetchrow(
            "select * from public.enqueue_document($1,$2)", identity, owner
        )
        return await conn.fetchrow(
            """update public.processing_jobs set max_attempts=$3
            where owner_id=$1 and id=$2 returning *""",
            owner,
            job["id"],
            self.max_attempts,
        )

    async def latest_job(self, owner: UUID, identity: UUID) -> Job:
        await self.get(owner, "documents", identity)
        row = await self.pool.fetchrow(
            """select * from public.processing_jobs where owner_id=$1 and document_id=$2
            order by created_at desc,id desc limit 1""",
            owner,
            identity,
        )
        if row is None:
            raise missing()
        return Job.model_validate(dict(row))

    async def pages(self, owner: UUID, identity: UUID) -> dict:
        doc = await self.get(owner, "documents", identity)
        if doc["status"] != "ready":
            raise conflict()
        return {
            "items": [
                Page.model_validate(dict(row))
                for row in await self.pool.fetch(
                    "select * from public.document_pages where owner_id=$1 and document_id=$2 order by page_number",
                    owner,
                    identity,
                )
            ]
        }

    async def sign_asset(
        self, owner: UUID, identity: UUID, page: UUID | None, storage: Storage
    ) -> dict:
        async with self.pool.acquire() as conn, conn.transaction():
            doc = await conn.fetchrow(
                "select * from public.documents where owner_id=$1 and id=$2 for share",
                owner,
                identity,
            )
            if not doc or doc["status"] == "deleting":
                raise missing()
            if doc["status"] != "ready":
                raise conflict()
            bucket, key, content_type = (
                "documents",
                doc["storage_path"],
                "application/pdf",
            )
            expected_key = f"{owner}/{identity}/original.pdf"
            if page is not None:
                row = await conn.fetchrow(
                    "select image_path from public.document_pages where owner_id=$1 and document_id=$2 and id=$3",
                    owner,
                    identity,
                    page,
                )
                if row is None:
                    raise missing()
                bucket, key, content_type = (
                    "page-images",
                    row["image_path"],
                    "image/png",
                )
                expected_key = f"{owner}/{identity}/{page}.png"
            if key != expected_key:
                # Row ownership alone must not authorize an unrelated object when
                # persisted metadata is inconsistent. Both paths are server-generated.
                raise ValueError("Source object identity mismatch")
            # Keep a source read lock until the capability has been minted.
            try:
                return await storage.sign(bucket, key, content_type)
            except (httpx.HTTPError, ValueError, TimeoutError):
                log.warning("source_signing_failed", extra={"safe_code": "SOURCE_SIGNING_FAILED"})
                raise

    async def source_exists(self, owner: UUID, identity: UUID) -> bool:
        return await self.pool.fetchval(
            "select exists(select 1 from public.documents where owner_id=$1 and id=$2)",
            owner,
            identity,
        )

    async def conversation(
        self, owner: UUID, identity: UUID, conn=None, row=None
    ) -> Conversation:
        db = conn or self.pool
        row = row or await self.get(owner, "conversations", identity, db)
        scope = await db.fetch(
            """select d.id,d.status from public.documents d join public.conversation_documents cd
            on cd.document_id=d.id and cd.owner_id=d.owner_id where cd.owner_id=$1 and cd.conversation_id=$2 order by d.id""",
            owner,
            identity,
        )
        return Conversation(
            **{key: row[key] for key in ("id", "title", "created_at", "updated_at")},
            document_ids=[r["id"] for r in scope],
            scope_available=bool(scope)
            and row["scope_invalidated_at"] is None
            and all(r["status"] == "ready" for r in scope),
        )

    async def create_conversation(
        self, owner: UUID, data: ConversationInput
    ) -> Conversation:
        identity = uuid4()
        async with self.pool.acquire() as conn, conn.transaction():
            docs = await conn.fetch(
                """select id,status from public.documents where owner_id=$1 and id=any($2::uuid[]) order by id for share""",
                owner,
                data.document_ids,
            )
            if len(docs) != len(data.document_ids):
                raise missing()
            if any(r["status"] != "ready" for r in docs):
                raise conflict()
            await conn.execute(
                "insert into public.conversations(id,owner_id,title) values($1,$2,$3)",
                identity,
                owner,
                data.title,
            )
            await conn.executemany(
                "insert into public.conversation_documents(conversation_id,document_id,owner_id) values($1,$2,$3)",
                [(identity, d, owner) for d in data.document_ids],
            )
            return await self.conversation(owner, identity, conn)

    async def delete_conversation(self, owner: UUID, identity: UUID) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await self.get(owner, "conversations", identity, conn, True)
            await conn.execute(
                """update public.idempotency_requests set status='failed',response_status=404,
                response_body=$3::jsonb,resource_ids='{}'::jsonb where owner_id=$1
                and operation='create_message' and resource_ids->>'conversation_id'=$2""",
                owner,
                str(identity),
                encoded(missing().body()),
            )
            await conn.execute(
                "delete from public.conversations where owner_id=$1 and id=$2",
                owner,
                identity,
            )

    async def message(
        self, owner: UUID, identity: UUID, conn=None, row=None
    ) -> Message:
        db = conn or self.pool
        row = row or await db.fetchrow(
            "select * from public.messages where owner_id=$1 and id=$2", owner, identity
        )
        if row is None:
            raise missing()
        citations = await db.fetch(
            """select c.id,c.document_id,c.page_id,p.page_number,c.label as rank,c.index_version
            from public.citations c join public.document_pages p on p.id=c.page_id and p.owner_id=c.owner_id
            where c.owner_id=$1 and c.message_id=$2 order by c.label""",
            owner,
            identity,
        )
        return Message(
            **{
                key: row[key]
                for key in (
                    "id",
                    "conversation_id",
                    "role",
                    "status",
                    "answer_status",
                    "created_at",
                    "error_code",
                )
            },
            content=row["content"] or None,
            citations=[dict(c) for c in citations],
        )

    async def locked_scope(
        self, conn: asyncpg.Connection, owner: UUID, identity: UUID
    ) -> list[asyncpg.Record]:
        await self.get(owner, "conversations", identity, conn)
        docs = await conn.fetch(
            """select d.* from public.documents d join public.conversation_documents cd on
            cd.document_id=d.id and cd.owner_id=d.owner_id where cd.owner_id=$1 and cd.conversation_id=$2
            order by d.id for share of d""",
            owner,
            identity,
        )
        conv = await self.get(owner, "conversations", identity, conn, True)
        if (
            not docs
            or conv["scope_invalidated_at"]
            or any(d["status"] != "ready" for d in docs)
        ):
            raise APIError(
                409,
                "scope_unavailable",
                "Conversation sources are unavailable; create a new conversation.",
            )
        return docs

    async def start_turn(
        self,
        owner: UUID,
        identity: UUID,
        question: Question,
        user_id: UUID,
        assistant_id: UUID,
        key: UUID,
    ) -> tuple[list[dict], list[dict]]:
        async with self.pool.acquire() as conn, conn.transaction():
            docs = await self.locked_scope(conn, owner, identity)
            # Recovery may have terminalized the reservation during a lock wait.
            # Refresh the in-progress timestamp atomically when starting the turn.
            started = await conn.fetchval(
                """update public.idempotency_requests set updated_at=now()
                where owner_id=$1 and operation='create_message' and key=$2 and status='in_progress'
                and resource_ids @> $3::jsonb returning id""",
                owner, key, encoded({"conversation_id": identity, "user_id": user_id, "assistant_id": assistant_id}),
            )
            if started is None:
                raise conflict("Conversation turn is no longer active.")
            if await conn.fetchval(
                "select exists(select 1 from public.messages where owner_id=$1 and conversation_id=$2 and status='pending')",
                owner,
                identity,
            ):
                raise conflict("A conversation turn is already in progress.")
            await conn.execute(
                "insert into public.messages(id,owner_id,conversation_id,role,status,content) values($1,$2,$3,'user','completed',$4)",
                user_id,
                owner,
                identity,
                question.content,
            )
            await conn.execute(
                "insert into public.messages(id,owner_id,conversation_id,role,status) values($1,$2,$3,'assistant','pending')",
                assistant_id,
                owner,
                identity,
            )
            history = await conn.fetch(
                """select role,left(content,16000) as content from public.messages where owner_id=$1 and conversation_id=$2
                and status='completed' and id<>$3 order by created_at desc,id desc limit 20""",
                owner,
                identity,
                user_id,
            )
            return [
                {
                    "document_id": d["id"],
                    "index_version": d["index_version"],
                    "pipeline_fingerprint": d["pipeline_fingerprint"],
                }
                for d in docs
            ], [dict(h) for h in reversed(history)]

    async def validate_hits(
        self, owner: UUID, indexes: list[dict], hits: list[dict], top_k: int
    ) -> list[dict]:
        if not isinstance(hits, list) or len(hits) > top_k:
            raise ValueError("Invalid retrieved sources")
        allowed = {str(i["document_id"]): str(i["index_version"]) for i in indexes}
        seen = set()
        pages_seen = set()
        ranks_seen = set()
        for hit in hits:
            page, document, version = (
                UUID(hit["page_id"]),
                UUID(hit["document_id"]),
                UUID(hit["index_version"]),
            )
            citation = UUID(hit["id"])
            if (
                str(document) not in allowed
                or str(version) != allowed[str(document)]
                or citation in seen
                or (document, page) in pages_seen
            ):
                raise ValueError("Out-of-scope source")
            rank, page_number, score = hit.get("rank"), hit.get("page_number"), hit.get("score")
            if (
                type(rank) is not int or not 1 <= rank <= top_k or rank in ranks_seen
                or type(page_number) is not int or page_number < 1
                or type(score) not in (float, int) or not -1.001 <= score <= 1.001
            ):
                raise ValueError("Invalid retrieval metadata")
            seen.add(citation)
            pages_seen.add((document, page))
            ranks_seen.add(rank)
            row = await self.pool.fetchrow(
                "select * from public.document_pages where owner_id=$1 and document_id=$2 and id=$3",
                owner,
                document,
                page,
            )
            if (
                row is None
                or row["page_number"] != page_number
                or hit["image"] != {"bucket": "page-images", "key": row["image_path"]}
            ):
                raise ValueError("Source page mismatch")
        return hits

    async def complete_turn(
        self,
        owner: UUID,
        identity: UUID,
        user_id: UUID,
        assistant_id: UUID,
        key: UUID,
        answer: dict,
        hits: list[dict],
    ) -> dict:
        ids = answer["citation_ids"]
        sources = {h["id"]: h for h in hits}
        if (
            not isinstance(answer["content"], str)
            or not 1 <= len(answer["content"]) <= 16000
            or len(ids) != len(set(ids))
            or not set(ids) <= sources.keys()
        ):
            raise ValueError("Invalid answer citations")
        if answer["answer_status"] not in {"grounded", "insufficient_evidence"} or (
            answer["answer_status"] == "grounded" and not ids
        ):
            raise ValueError("Ungrounded answer")
        if answer["answer_status"] == "insufficient_evidence" and ids:
            raise ValueError("Abstention contains citations")
        async with self.pool.acquire() as conn, conn.transaction():
            await self.locked_scope(conn, owner, identity)
            updated = await conn.fetchval(
                """update public.messages set content=$3,status='completed',answer_status=$4,
                generation_metadata=$5::jsonb where owner_id=$1 and id=$2 and status='pending' returning id""",
                owner,
                assistant_id,
                answer["content"],
                answer["answer_status"],
                encoded({"model": str(answer["model"])[:255]}),
            )
            if not updated:
                raise conflict("Conversation turn is no longer active.")
            for citation_id in ids:
                hit = sources[citation_id]
                await conn.execute(
                    """insert into public.citations(id,message_id,conversation_id,owner_id,document_id,page_id,label,score,index_version)
                    values($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                    UUID(citation_id),
                    assistant_id,
                    identity,
                    owner,
                    UUID(hit["document_id"]),
                    UUID(hit["page_id"]),
                    hit["rank"],
                    max(-1, min(1, hit["score"])),
                    UUID(hit["index_version"]),
                )
            result = {
                "user_message": await self.message(owner, user_id, conn),
                "assistant_message": await self.message(owner, assistant_id, conn),
            }
            if not await self.finish(owner, "create_message", key, result, 201,
                                     {"conversation_id": identity, "user_id": user_id, "assistant_id": assistant_id}, conn):
                # Roll back the answer and its citations together if recovery or
                # key reuse revoked this particular turn's authority to publish.
                raise conflict("Conversation turn is no longer active.")
            return result

    async def fail_turn(
        self, owner: UUID, assistant_id: UUID, key: UUID, error: APIError
    ) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """update public.messages set status='failed',error_code=$3 where owner_id=$1 and id=$2 and status='pending'""",
                owner,
                assistant_id,
                error.code.upper(),
            )
            await self.finish(
                owner, "create_message", key, error.body(), error.status, {"assistant_id": assistant_id}, conn
            )
