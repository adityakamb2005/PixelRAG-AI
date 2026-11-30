"""Inspect or remove a bounded batch of cataloged objects for a drained frozen account."""
import argparse
import asyncio
import json
import re
from uuid import UUID

import asyncpg
import httpx

from .config import Settings
from .gateways import Storage
from .prune_indexes import same_project


BATCH = 32
BUCKETS = ("documents", "page-images", "retrieval-artifacts")
UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-{version}[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
UUID4_PATTERN = UUID_PATTERN.replace("{version}", "4")
PAGE_PATTERN = UUID_PATTERN.replace("{version}", "5")
OBJECT_SUFFIXES = ("original[.]pdf", PAGE_PATTERN + "[.]png",
                   UUID4_PATTERN + "/(index[.]faiss|manifest[.]json)")


class NotDrained(Exception):
    """Freeze, quiet period or catalog prerequisites are incomplete."""


async def sweep(conn: asyncpg.Connection, owner: UUID, storage: Storage | None) -> dict:
    if not isinstance(owner, UUID):
        raise ValueError("Invalid account scope")
    prefix = str(owner) + "/"
    patterns = [f"^{prefix}({UUID4_PATTERN})/{suffix}$" for suffix in OBJECT_SUFFIXES]
    async with asyncio.timeout(25), conn.transaction(isolation="read_committed"):
        await conn.execute("SET LOCAL row_security=off")
        await conn.execute("SET LOCAL search_path=pg_catalog")
        await conn.execute("SET LOCAL statement_timeout='4s'")
        await conn.execute("SET LOCAL lock_timeout='500ms'")
        # Serialize the sweeps for this owner and retain the freeze until all checks end.
        frozen = await conn.fetchval("""SELECT frozen_at FROM pixelrag_private.account_write_gates
            WHERE owner_id=$1 AND frozen_at<=clock_timestamp()-interval '61 minutes' FOR UPDATE""", owner)
        if frozen is None:
            raise NotDrained()
        blocked = await conn.fetchval("""SELECT
            EXISTS(SELECT FROM public.documents WHERE owner_id=$1)
            OR EXISTS(SELECT FROM public.processing_jobs WHERE owner_id=$1)
            OR EXISTS(SELECT FROM public.idempotency_requests WHERE owner_id=$1 AND
                  (status='in_progress' OR (operation='upload_document' AND status='failed'
                   AND resource_ids ? 'document_id')))
            OR (SELECT count(*) FROM storage.buckets WHERE id=ANY($2::text[]) AND public=false) <> 3""",
            owner, BUCKETS)
        if blocked:
            raise NotDrained()
        rows = await conn.fetch("""SELECT o.bucket_id, o.name
            FROM storage.objects o JOIN unnest($1::text[], $2::text[]) AS rule(bucket_id, pattern)
              ON o.bucket_id=rule.bucket_id
            WHERE starts_with(o.name,$3) AND o.name ~ rule.pattern
            AND (o.owner_id IS NULL OR o.owner_id=$4)
            AND o.updated_at <= clock_timestamp()-interval '61 minutes'
            AND to_jsonb(o)->>'archived_at' IS NULL
            AND NOT EXISTS(SELECT FROM storage.objects sibling WHERE sibling.bucket_id=o.bucket_id
                AND sibling.name=o.name AND sibling.id<>o.id)
            AND NOT EXISTS(SELECT FROM public.documents d
                WHERE d.id=(regexp_match(o.name,rule.pattern))[1]::uuid)
            ORDER BY o.bucket_id,o.name LIMIT $5""",
            BUCKETS, patterns, prefix, str(owner), BATCH)
        confirmed = 0
        for bucket, pattern in zip(BUCKETS, patterns, strict=True):
            keys = [row["name"] for row in rows if row["bucket_id"] == bucket]
            if any(not re.fullmatch(pattern, key) for key in keys):
                raise RuntimeError("Unexpected object selection")
            if storage is not None and keys:
                await storage.delete_keys(bucket, keys)
                if await conn.fetchval("""SELECT EXISTS(SELECT FROM storage.objects
                    WHERE bucket_id=$1 AND name=ANY($2::text[]))""", bucket, keys):
                    raise RuntimeError("Storage deletion unconfirmed")
                confirmed += len(keys)
        return {"mode": "inspect" if storage is None else "apply",
                "selected": len(rows), "confirmed_absent": confirmed}


async def run(owner: UUID, apply: bool) -> dict:
    settings = Settings()
    dsn = settings.database_url.get_secret_value()
    if apply and not same_project(dsn, settings.supabase_url):
        raise NotDrained()
    connection = await asyncpg.connect(dsn, timeout=5, command_timeout=4, statement_cache_size=0,
                                       ssl="verify-full" if apply else None)
    try:
        if not apply:
            return await sweep(connection, owner, None)
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
            return await sweep(connection, owner, Storage(settings, client))
    finally:
        await connection.close(timeout=2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        report = asyncio.run(run(UUID(args.owner), args.apply))
    except NotDrained:
        print('{"code":"orphan_sweep_ineligible"}')
        return 1
    except Exception:
        print('{"code":"orphan_sweep_unconfirmed"}')
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
