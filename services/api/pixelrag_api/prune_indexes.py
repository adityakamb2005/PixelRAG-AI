"""Inspect or prune one batch of unpublished index objects for one ready document."""
import argparse
import asyncio
import json
import re
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

import asyncpg
import httpx

from .config import Settings
from .gateways import Storage


BUCKET = "retrieval-artifacts"
BATCH = 32
VERSION_PATTERN = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def same_project(dsn: str, origin: str) -> bool:
    """Require an unambiguous managed Supabase target before destructive HTTP."""
    db, api = urlsplit(dsn), urlsplit(origin)
    match = re.fullmatch(r"([a-z0-9]{20})\.supabase\.co", api.hostname or "")
    if not match or api.scheme != "https" or api.netloc != api.hostname or api.path not in ("", "/"):
        return False
    if api.query or api.fragment or db.scheme not in ("postgres", "postgresql") or db.path != "/postgres":
        return False
    if db.fragment or any(k not in {"sslmode", "sslrootcert"} for k, _ in parse_qsl(db.query, keep_blank_values=True)):
        return False
    ref = match[1]
    # asyncpg accepts multiple hosts in one DSN. Validate the entire authority.
    authority = db.netloc.rsplit("@", 1)[-1]
    if not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?", authority):
        return False
    return db.hostname == f"db.{ref}.supabase.co" or (
        re.fullmatch(r"[a-z0-9-]+\.pooler\.supabase\.com", db.hostname or "") is not None
        and (db.username or "").endswith("." + ref)
    )


class NotEligible(Exception):
    """The document or its current work prevents an operator prune."""


async def prune(conn: asyncpg.Connection, owner: UUID, document: UUID, storage: Storage | None) -> dict:
    if not isinstance(owner, UUID) or not isinstance(document, UUID):
        raise ValueError("Invalid prune scope")
    prefix = f"{owner}/{document}/"
    pattern = "^" + prefix + VERSION_PATTERN + "/(index[.]faiss|manifest[.]json)$"
    async with asyncio.timeout(15), conn.transaction(isolation="read_committed"):
        await conn.execute("SET LOCAL row_security=off")
        await conn.execute("SET LOCAL search_path=pg_catalog")
        await conn.execute("SET LOCAL lock_timeout='500ms'")
        await conn.execute("SET LOCAL statement_timeout='3s'")
        current = await conn.fetchval(
            """SELECT index_version FROM public.documents
               WHERE owner_id=$1 AND id=$2 AND status='ready' FOR UPDATE""", owner, document,
        )
        if current is None:
            raise NotEligible()
        # Queue operations lock the document first. Turn start/completion lock it FOR SHARE.
        busy = await conn.fetchval(
            """SELECT EXISTS(SELECT FROM public.processing_jobs WHERE owner_id=$1 AND document_id=$2
                                AND status IN ('queued','rendering','embedding','indexing'))
                   OR EXISTS(SELECT FROM public.conversation_documents cd JOIN public.messages m
                                ON m.owner_id=cd.owner_id AND m.conversation_id=cd.conversation_id
                             WHERE cd.owner_id=$1 AND cd.document_id=$2 AND m.status='pending')""",
            owner, document,
        )
        if busy:
            raise NotEligible()
        rows = await conn.fetch(
            """SELECT o.name FROM storage.objects o
               WHERE o.bucket_id=$1 AND starts_with(o.name,$2) AND o.name ~ $3
               AND split_part(o.name,'/',3) <> $4
               AND NOT EXISTS(SELECT FROM public.citations c WHERE c.owner_id=$5 AND c.document_id=$6
                                  AND c.index_version::text=split_part(o.name,'/',3))
               ORDER BY o.name LIMIT $7""",
            BUCKET, prefix, pattern, str(current), owner, document, BATCH,
        )
        keys = [row["name"] for row in rows]
        if any(not re.fullmatch(pattern, key) or key.split("/")[2] == str(current) for key in keys):
            raise RuntimeError("Unexpected artifact selection")
        if storage is not None and keys:
            await storage.delete_keys(BUCKET, keys)
            remaining = await conn.fetchval(
                "SELECT EXISTS(SELECT FROM storage.objects WHERE bucket_id=$1 AND name=ANY($2::text[]))",
                BUCKET, keys,
            )
            if remaining:
                raise RuntimeError("Storage deletion unconfirmed")
        return {"mode": "inspect" if storage is None else "apply", "selected": len(keys),
                "confirmed_absent": len(keys) if storage is not None else 0}


async def run(owner: UUID, document: UUID, apply: bool) -> dict:
    settings = Settings()
    dsn = settings.database_url.get_secret_value()
    if apply and not same_project(dsn, settings.supabase_url):
        raise NotEligible()
    conn = await asyncpg.connect(dsn, timeout=5, command_timeout=4, statement_cache_size=0,
                                 ssl="verify-full" if apply else None)
    try:
        if not apply:
            return await prune(conn, owner, document, None)
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
            return await prune(conn, owner, document, Storage(settings, client))
    finally:
        await conn.close(timeout=2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--document", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        report = asyncio.run(run(UUID(args.owner), UUID(args.document), args.apply))
    except NotEligible:
        print('{"code":"prune_ineligible"}')
        return 1
    except Exception:
        # Configuration, DB and provider errors may contain DSNs, object keys or tokens.
        print('{"code":"prune_unconfirmed"}')
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
