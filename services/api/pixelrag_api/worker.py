"""Run separately: python -m pixelrag_api.worker. PostgreSQL owns durability."""

import asyncio
import json
import logging
import re
import signal
import time
from uuid import UUID, uuid4, uuid5

import asyncpg
import httpx

from .config import Settings
from .errors import APIError, missing
from .gateways import AI, Storage
from .repository import encoded
from .worker_logging import configure_worker_logging

log = logging.getLogger("pixelrag_worker")


class LostLease(Exception):
    pass


def valid_manifest(result: dict, manifest: dict, job: dict) -> list[dict]:
    owner, document, version = (
        str(job["owner_id"]),
        str(job["document_id"]),
        str(job["index_version"]),
    )
    index = result["index"]
    if (
        str(index["document_id"]) != document
        or str(index["index_version"]) != version
        or not isinstance(index["pipeline_fingerprint"], str)
        or not index["pipeline_fingerprint"].strip()
    ):
        raise ValueError("Index identity mismatch")
    if (
        manifest["index"] != index
        or manifest["source_sha256"] != job["sha256"]
        or manifest["owner_id"] != owner
        or type(manifest["schema_version"]) is not int
        or manifest["schema_version"] != 1
    ):
        raise ValueError("Manifest source mismatch")
    pages = manifest["pages"]
    if (not isinstance(pages, list) or not isinstance(result["pages"], list)
            or not 1 <= len(pages) <= 100 or len(pages) != len(result["pages"])):
        raise ValueError("Manifest page count")
    for number, (page, response_page) in enumerate(
        zip(pages, result["pages"], strict=True), 1
    ):
        identity = str(uuid5(UUID(document), f"page:{number}"))
        if (
            str(page["id"]) != identity
            or str(page["document_id"]) != document
            or type(page["page_number"]) is not int
            or page["page_number"] != number
        ):
            raise ValueError("Manifest page identity")
        if (
            type(page["width"]) is not int
            or type(page["height"]) is not int
            or page["width"] <= 0
            or page["height"] <= 0
            or page["width"] * page["height"] > 40000000
        ):
            raise ValueError("Page dimensions")
        expected = {
            "bucket": "page-images",
            "key": f"{owner}/{document}/{identity}.png",
        }
        if page["image"] != expected or not re.fullmatch(
            "[a-f0-9]{64}", page["image_sha256"]
        ):
            raise ValueError("Manifest page hash/path")
        for key in ("id", "document_id", "page_number", "width", "height", "image"):
            if page[key] != response_page[key]:
                raise ValueError("Build response mismatch")
        if any(type(response_page[key]) is not int for key in ("page_number", "width", "height")):
            raise ValueError("Build response integer metadata")
    vectors = manifest["vectors"]
    if (
        # The current whole-page adapter has exactly one mapped row per page.
        # Publishing extra rows would produce an index the AI loader rejects.
        type(vectors["count"]) is not int
        or vectors["count"] != len(pages)
        or type(vectors["dimension"]) is not int
        or vectors["dimension"] != 2048
        or vectors["key"] != f"{owner}/{document}/{version}/index.faiss"
        or not re.fullmatch("[a-f0-9]{64}", vectors["sha256"])
    ):
        raise ValueError("Invalid vector metadata")
    return pages


class Queue:
    def __init__(self, pool: asyncpg.Pool, settings: Settings):
        self.pool, self.settings = pool, settings

    async def claim(self) -> dict | None:
        # Document-before-job locking is shared by retry/delete/publish.
        for _ in range(20):
            async with self.pool.acquire() as conn, conn.transaction():
                doc = await conn.fetchrow("""select d.* from public.documents d
                    where exists(select 1 from public.processing_jobs j where j.document_id=d.id and j.owner_id=d.owner_id
                    and (j.kind='delete' or not exists(select 1 from pixelrag_private.account_write_gates g
                         where g.owner_id=d.owner_id and g.frozen_at is not null))
                    and ((j.status='queued' and j.available_at<=statement_timestamp()) or
                         (j.status in ('rendering','embedding','indexing') and j.lease_expires_at<=statement_timestamp())))
                    order by d.created_at,d.id for update of d skip locked limit 1""")
                if not doc:
                    return None
                job = await conn.fetchrow(
                    """select * from public.processing_jobs where owner_id=$1 and document_id=$2
                    and ((status='queued' and available_at<=statement_timestamp()) or
                         (status in ('rendering','embedding','indexing') and lease_expires_at<=statement_timestamp()))
                    for update""",
                    doc["owner_id"],
                    doc["id"],
                )
                if job is None:
                    # The first statement may have seen a job another transaction
                    # renewed or completed just before the document lock was taken.
                    continue
                if job["kind"] == "ingest" and not await conn.fetchval(
                    "select pixelrag_private.admit_write($1)", doc["owner_id"],
                ):
                    continue  # Freeze committed after the candidate snapshot.
                if job["attempt"] >= job["max_attempts"]:
                    await self._terminal(conn, job, "ATTEMPTS_EXHAUSTED")
                    continue
                if (job["kind"] == "ingest" and doc["status"] == "deleting") or (
                    job["kind"] == "delete" and doc["status"] != "deleting"
                ):
                    await self._terminal(conn, job, "INVALID_DOCUMENT_STATE")
                    continue
                lease = uuid4()
                row = await conn.fetchrow(
                    """update public.processing_jobs set attempt=attempt+1,status=$4,
                    lease_token=$3,lease_expires_at=clock_timestamp()+make_interval(secs=>$5),worker_id=$6,error_code=null
                    where owner_id=$1 and id=$2 returning *""",
                    doc["owner_id"],
                    job["id"],
                    lease,
                    "rendering" if job["kind"] == "ingest" else "indexing",
                    self.settings.job_lease_seconds,
                    "worker",
                )
                if job["kind"] == "ingest":
                    await conn.execute(
                        "update public.documents set status='processing',error_code=null where owner_id=$1 and id=$2",
                        doc["owner_id"],
                        doc["id"],
                    )
                return {
                    **dict(row),
                    "sha256": doc["sha256"],
                    "storage_path": doc["storage_path"],
                    "index_version": uuid4(),
                }
        return None

    async def _terminal(self, conn: asyncpg.Connection, job: dict, code: str) -> None:
        await conn.execute(
            """update public.processing_jobs set status='failed',finished_at=now(),error_code=$3,
            lease_token=null,lease_expires_at=null where owner_id=$1 and id=$2""",
            job["owner_id"],
            job["id"],
            code,
        )
        await conn.execute(
            """update public.documents set status=case when $3='delete' then 'deleting' else 'failed' end,error_code=$4
            where owner_id=$1 and id=$2""",
            job["owner_id"],
            job["document_id"],
            job["kind"],
            code,
        )

    async def fence(self, conn: asyncpg.Connection, job: dict) -> asyncpg.Record:
        doc = await conn.fetchrow(
            "select * from public.documents where owner_id=$1 and id=$2 for update",
            job["owner_id"],
            job["document_id"],
        )
        # Job mutators acquire the document first. Evaluate expiry in the next
        # statement, after any wait on that lock, rather than at transaction start.
        current = await conn.fetchrow(
            """select * from public.processing_jobs where owner_id=$1 and id=$2 and lease_token=$3
            and attempt=$4 and document_id=$5 and kind=$6 and lease_expires_at>clock_timestamp()
            and status in ('rendering','embedding','indexing') for update""",
            job["owner_id"],
            job["id"],
            job["lease_token"],
            job["attempt"],
            job["document_id"],
            job["kind"],
        )
        if (
            not doc
            or not current
            or (doc["status"] == "deleting") != (job["kind"] == "delete")
        ):
            raise LostLease()
        if job["kind"] == "ingest" and not await conn.fetchval(
            "select pixelrag_private.admit_write($1)", job["owner_id"],
        ):
            raise LostLease()
        return doc

    async def heartbeat(self, job: dict) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await self.fence(conn, job)
            await conn.execute(
                """update public.processing_jobs set lease_expires_at=clock_timestamp()+make_interval(secs=>$4)
                where owner_id=$1 and id=$2 and lease_token=$3""",
                job["owner_id"],
                job["id"],
                job["lease_token"],
                self.settings.job_lease_seconds,
            )

    async def stage(self, job: dict, status: str) -> None:
        if status not in {"rendering", "embedding", "indexing"}:
            raise ValueError("Invalid job stage")
        async with self.pool.acquire() as conn, conn.transaction():
            await self.fence(conn, job)
            await conn.execute(
                "update public.processing_jobs set status=$4 where owner_id=$1 and id=$2 and lease_token=$3",
                job["owner_id"],
                job["id"],
                job["lease_token"],
                status,
            )

    async def fail(self, job: dict, code: str) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await self.fence(conn, job)
            if job["attempt"] >= job["max_attempts"]:
                await self._terminal(conn, job, code)
            else:
                await conn.execute(
                    """update public.processing_jobs set status='queued',available_at=now()+make_interval(secs=>$4),
                    lease_token=null,lease_expires_at=null,error_code=$3 where owner_id=$1 and id=$2""",
                    job["owner_id"],
                    job["id"],
                    code,
                    min(300, 2 ** job["attempt"] * 5),
                )
                if job["kind"] == "ingest":
                    await conn.execute(
                        "update public.documents set status='queued',error_code=$3 where owner_id=$1 and id=$2",
                        job["owner_id"],
                        job["document_id"],
                        code,
                    )

    async def publish(self, job: dict, result: dict, pages: list[dict]) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await self.fence(conn, job)
            for page in pages:
                old = await conn.fetchrow(
                    "select * from public.document_pages where owner_id=$1 and document_id=$2 and id=$3",
                    job["owner_id"],
                    job["document_id"],
                    UUID(page["id"]),
                )
                if old:
                    if any(
                        old[k] != page[k]
                        for k in ("page_number", "width", "height", "image_sha256")
                    ):
                        raise ValueError("Immutable page mismatch")
                else:
                    await conn.execute(
                        """insert into public.document_pages(id,document_id,owner_id,page_number,image_path,width,height,image_sha256)
                        values($1,$2,$3,$4,$5,$6,$7,$8)""",
                        UUID(page["id"]),
                        job["document_id"],
                        job["owner_id"],
                        page["page_number"],
                        page["image"]["key"],
                        page["width"],
                        page["height"],
                        page["image_sha256"],
                    )
            await conn.execute(
                """update public.documents set status='ready',page_count=$3,index_version=$4,
                pipeline_fingerprint=$5,error_code=null where owner_id=$1 and id=$2""",
                job["owner_id"],
                job["document_id"],
                len(pages),
                job["index_version"],
                result["index"]["pipeline_fingerprint"],
            )
            await conn.execute(
                """update public.processing_jobs set status='completed',finished_at=now(),lease_token=null,lease_expires_at=null
                where owner_id=$1 and id=$2 and lease_token=$3""",
                job["owner_id"],
                job["id"],
                job["lease_token"],
            )

    async def delete(self, job: dict) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await self.fence(conn, job)
            await conn.execute(
                """update public.idempotency_requests set status='failed',response_status=404,
                response_body=$3::jsonb,resource_ids='{}'::jsonb where owner_id=$1 and operation='upload_document'
                and resource_ids->>'document_id'=$2""",
                job["owner_id"],
                str(job["document_id"]),
                encoded(missing().body()),
            )
            await conn.execute(
                """update public.idempotency_requests set status='failed',response_status=409,
                response_body=$3::jsonb,resource_ids='{}'::jsonb where owner_id=$1 and operation='create_message'
                and resource_ids->>'conversation_id' in (
                    select conversation_id::text from public.conversation_documents where owner_id=$1 and document_id=$2)""",
                job["owner_id"],
                job["document_id"],
                encoded(
                    APIError(
                        409,
                        "scope_unavailable",
                        "Conversation sources are unavailable; create a new conversation.",
                    ).body()
                ),
            )
            await conn.execute(
                "delete from public.documents where owner_id=$1 and id=$2 and status='deleting'",
                job["owner_id"],
                job["document_id"],
            )

    async def recover_messages(self) -> None:
        # 90s deadline + generous crash margin; live requests finish before this cutoff.
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("""update public.messages set status='failed',error_code='API_RESTART'
                where status='pending' and updated_at<now()-interval '5 minutes'""")
            error = APIError(
                502,
                "ai_unavailable",
                "The request was interrupted. Submit a new request.",
                True,
            )
            await conn.execute(
                """update public.idempotency_requests set status='failed',response_status=502,response_body=$1::jsonb
                where status='in_progress' and operation='create_message' and updated_at<now()-interval '5 minutes'""",
                encoded(error.body()),
            )

    @staticmethod
    async def _purge_abandoned_upload(conn: asyncpg.Connection, row: asyncpg.Record,
                                      storage: Storage, deadline: float) -> bool:
        try:
            identity = UUID(json.loads(row["resource_ids"])["document_id"])
        except (ValueError, TypeError, AttributeError):
            return False
        exists = await conn.fetchval(
            "select exists(select 1 from public.documents where owner_id=$1 and id=$2)",
            row["owner_id"], identity,
        )
        if exists:
            return True
        try:
            async with asyncio.timeout_at(deadline):
                await storage.purge(str(row["owner_id"]), str(identity))
        except Exception:
            # Retain the reference if even part of this purge is uncertain.
            return False
        return True

    async def reconcile_uploads(self, storage: Storage) -> None:
        # One transaction per reservation. The same row fences create_document;
        # never purge a committed document or lock a batch across Storage calls.
        error = APIError(502, "storage_unavailable", "The upload was interrupted. Submit a new request.", True)
        incomplete = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30
        for _ in range(20):
            if loop.time() >= deadline:
                break
            async with self.pool.acquire() as conn, conn.transaction():
                row = await conn.fetchrow("""select * from public.idempotency_requests where operation='upload_document'
                    and status in ('in_progress','failed') and updated_at<now()-interval '10 minutes'
                    and resource_ids ? 'document_id' order by updated_at,id limit 1 for update skip locked""")
                if row is None:
                    break
                cleared = await self._purge_abandoned_upload(conn, row, storage, deadline)
                incomplete |= not cleared
                await conn.execute(
                    """update public.idempotency_requests set status='failed',
                    resource_ids=case when $3 then '{}'::jsonb else resource_ids end,
                    response_status=case when status='failed' then response_status else 502 end,
                    response_body=case when status='failed' then response_body else $4::jsonb end
                    where owner_id=$1 and id=$2""",
                    row["owner_id"], row["id"], cleared, encoded(error.body()),
                )
        if incomplete:
            # Worker.tick reports a single content-free maintenance event. The
            # updated_at trigger delays retries even when a provider fails fast.
            raise RuntimeError("Upload cleanup incomplete.")

    async def expire_requests(self) -> int:
        # Expiry is a bounded cache-maintenance operation, never permission to
        # abandon active work or forget a failed upload's unresolved artifacts.
        # The updated_at guard retains terminal/deletion responses >=24h even
        # when the original reservation's expires_at has already passed.
        async with self.pool.acquire() as conn, conn.transaction():
            removed = await conn.fetch("""with expired as (
                select r.id,r.owner_id from public.idempotency_requests r
                where r.status in ('completed','failed') and r.expires_at<=now()
                and r.updated_at<=now()-interval '24 hours'
                and (r.operation<>'upload_document' or r.status='completed' or r.resource_ids='{}'::jsonb)
                order by r.expires_at,r.id limit 100 for update skip locked
            ) delete from public.idempotency_requests r using expired e
                where r.owner_id=e.owner_id and r.id=e.id returning r.id""")
            return len(removed)


class Worker:
    def __init__(self, queue: Queue, ai: AI, storage: Storage):
        self.queue, self.ai, self.storage = queue, ai, storage

    async def tick(self) -> bool:
        # A transient failure in one recovery sweep must not terminate the worker
        # or prevent independent durable jobs from being claimed. Each sweep is
        # retryable on the next tick; cancellation remains a process shutdown.
        for stage, operation in (
            ("recover_messages", self.queue.recover_messages),
            ("reconcile_uploads", lambda: self.queue.reconcile_uploads(self.storage)),
            ("expire_requests", self.queue.expire_requests),
        ):
            started = time.monotonic()
            try:
                await operation()
            except Exception:
                log.warning("maintenance_failed", extra={
                    "stage": stage, "safe_code": "MAINTENANCE_FAILED",
                    "duration_seconds": round(time.monotonic() - started, 6),
                })
        job = await self.queue.claim()
        if job:
            await self.process(job)
            return True
        return False

    async def _heartbeat(self, job: dict) -> None:
        while True:
            await asyncio.sleep(self.queue.settings.job_lease_seconds / 3)
            await self.queue.heartbeat(job)

    async def process(self, job: dict) -> None:
        started = time.monotonic()
        stage = "starting"
        async def work():
            nonlocal stage
            await self.queue.heartbeat(job)
            if job["kind"] == "delete":
                stage = "deleting"
                await self.storage.purge(str(job["owner_id"]), str(job["document_id"]))
                await self.queue.delete(job)
                return
            stage = "building"
            result = await self.ai.call(
                "/internal/v1/indexes/build",
                {
                    "owner_id": job["owner_id"],
                    "document_id": job["document_id"],
                    "index_version": job["index_version"],
                    "source": {"bucket": "documents", "key": job["storage_path"]},
                    "sha256": job["sha256"],
                },
                timeout=self.queue.settings.ai_build_timeout_seconds,
            )
            stage = "manifest"
            manifest_ref = result["manifest"]
            expected = f"{job['owner_id']}/{job['document_id']}/{job['index_version']}/manifest.json"
            if manifest_ref != {"bucket": "retrieval-artifacts", "key": expected}:
                raise ValueError("Manifest reference mismatch")
            manifest = await self.storage.read_json("retrieval-artifacts", expected)
            pages = valid_manifest(result, manifest, job)
            await self.queue.stage(job, "indexing")
            stage = "verifying_index"
            await self.storage.verify_object(
                "retrieval-artifacts",
                manifest["vectors"]["key"],
                manifest["vectors"]["sha256"],
                256 * 1024 * 1024,
            )
            stage = "verifying_pages"
            for page in pages:
                await self.storage.verify_object(
                    "page-images",
                    page["image"]["key"],
                    page["image_sha256"],
                    20 * 1024 * 1024,
                )
            stage = "publishing"
            await self.queue.publish(job, result, pages)

        task = asyncio.create_task(work())
        heartbeat = asyncio.create_task(self._heartbeat(job))
        try:
            done, _ = await asyncio.wait(
                {task, heartbeat}, return_when=asyncio.FIRST_COMPLETED
            )
            # A successful fenced publication can clear the lease just as a final
            # heartbeat fires. If both finished, the work result is authoritative.
            if task in done:
                await task
            else:
                await heartbeat
                # A heartbeat loop is never expected to finish normally. Its exit
                # alone cannot be reported as successful document processing.
                raise LostLease()
            log.info("job_completed", extra={"job_id": str(job["id"]), "stage": stage,
                      "duration_seconds": round(time.monotonic() - started, 6)})
        except LostLease:
            log.warning("job_lease_lost", extra={"job_id": str(job["id"]), "stage": stage,
                        "duration_seconds": round(time.monotonic() - started, 6)})
        except Exception:
            try:
                await self.queue.fail(job, "PROCESSING_FAILED")
            except LostLease:
                pass
            log.warning(
                "job_failed",
                extra={"job_id": str(job["id"]), "safe_code": "PROCESSING_FAILED", "stage": stage,
                       "duration_seconds": round(time.monotonic() - started, 6)},
            )
        finally:
            task.cancel()
            heartbeat.cancel()
            await asyncio.gather(task, heartbeat, return_exceptions=True)


async def run() -> None:
    settings = Settings()
    pool = await asyncpg.create_pool(
        settings.database_url.get_secret_value(),
        min_size=1,
        max_size=5,
        command_timeout=30,
    )
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
            queue = Queue(pool, settings)
            worker = Worker(queue, AI(settings, client), Storage(settings, client))
            retry_delay = 2
            while True:
                started = time.monotonic()
                try:
                    processed = await worker.tick()
                except (
                    ConnectionError, TimeoutError, asyncpg.ConnectionDoesNotExistError,
                    asyncpg.ConnectionFailureError, asyncpg.AdminShutdownError,
                    asyncpg.CrashShutdownError, asyncpg.CannotConnectNowError,
                ):
                    # Resume with a new claim. An interrupted job remains fenced
                    # by PostgreSQL and can be reclaimed after its lease expires.
                    log.warning("worker_database_retry", extra={
                        "stage": "runtime", "safe_code": "WORKER_DATABASE_RETRY",
                        "duration_seconds": round(time.monotonic() - started, 6),
                    })
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(30, retry_delay * 2)
                    continue
                retry_delay = 2
                if not processed:
                    await asyncio.sleep(2)
    finally:
        # asyncpg terminates remaining connections if close() is cancelled.
        async with asyncio.timeout(5):
            await pool.close()


async def run_service() -> None:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    assert task is not None
    stopping = False

    def stop() -> None:
        nonlocal stopping
        if not stopping:
            stopping = True
            task.cancel()

    try:
        loop.add_signal_handler(signal.SIGTERM, stop)
    except NotImplementedError:
        # Windows event loops use asyncio.run's normal console interrupt path.
        await run()
        return
    try:
        await run()
    except asyncio.CancelledError:
        if not stopping:
            raise
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


def main() -> int:
    configure_worker_logging()
    try:
        asyncio.run(run_service())
    except (asyncio.CancelledError, KeyboardInterrupt):
        return 130
    except Exception:
        log.error("worker_failed", extra={"stage": "runtime", "safe_code": "WORKER_FAILED"})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main()) from None
