"""Retire drained account records and verify readiness for operator Auth removal."""

import argparse
import asyncio
import json
from uuid import UUID

import asyncpg

from .config import Settings
from .prune_frozen_orphans import BUCKETS
from .prune_indexes import same_project


BATCH = 128


class NotFinalizable(Exception):
    """An account has unresolved work, objects or admission state."""


async def check_drained(conn: asyncpg.Connection, owner: UUID) -> None:
    blocked = await conn.fetchval(
        """select
          exists(select from public.documents where owner_id=$1)
          or exists(select from public.processing_jobs where owner_id=$1)
          or exists(select from public.messages where owner_id=$1 and status='pending')
          or exists(select from public.idempotency_requests where owner_id=$1 and (
              status='in_progress' or (operation='upload_document' and status='failed'
                and resource_ids ? 'document_id')))
          or exists(select from storage.objects where owner_id=$2 or
              (bucket_id=any($3::text[]) and (name=$2 or starts_with(name,$2 || '/'))))
          or (select count(*) from storage.buckets where id=any($3::text[]) and public=false)<>3""",
        owner, str(owner), BUCKETS,
    )
    if blocked:
        raise NotFinalizable()


async def finalize(conn: asyncpg.Connection, owner: UUID, *, apply: bool) -> dict:
    async with asyncio.timeout(16), conn.transaction(isolation="read_committed"):
        await conn.execute("set local row_security=off")
        await conn.execute("set local search_path=pg_catalog")
        await conn.execute("set local statement_timeout='4s'")
        await conn.execute("set local lock_timeout='500ms'")
        gate = await conn.fetchrow(
            """select coalesce(frozen_at<=clock_timestamp()-interval '61 minutes',false) as old_enough
               from pixelrag_private.account_write_gates where owner_id=$1 for update""",
            owner,
        )
        auth_exists = await conn.fetchval("select exists(select from auth.users where id=$1)", owner)
        if auth_exists and (gate is None or not gate["old_enough"]):
            raise NotFinalizable()
        await check_drained(conn, owner)
        removed = 0
        if apply and auth_exists:
            # Remove message batches before allowing a conversation cascade.
            for table, eligibility in (
                ("messages", "status<>'pending'"),
                ("conversations", """not exists(select from public.messages m
                    where m.owner_id=$1 and m.conversation_id=t.id)"""),
                ("idempotency_requests", """status in ('failed','completed') and not
                    (operation='upload_document' and status='failed' and resource_ids ? 'document_id')"""),
            ):
                removed += await conn.fetchval(
                    f"""with batch as (
                        select id from public.{table} t where owner_id=$1 and {eligibility}
                        order by id limit $2 for update
                    ), removed as (
                        delete from public.{table} t using batch
                        where t.owner_id=$1 and t.id=batch.id returning 1
                    ) select count(*) from removed""",
                    owner, BATCH,
                )
            # A provider write that appeared during the operation invalidates the batch.
            await check_drained(conn, owner)
        remaining = await conn.fetchrow(
            """select
              (select count(*) from public.conversations where owner_id=$1) as conversations,
              (select count(*) from public.messages where owner_id=$1) as messages,
              (select count(*) from public.idempotency_requests where owner_id=$1) as requests""",
            owner,
        )
        if any(remaining.values()):
            if not auth_exists:
                raise NotFinalizable()
            status = "records_remaining"
        else:
            status = "ready_for_auth_removal" if auth_exists else "auth_absent"
        return {"status": status, "removed_records": removed, **dict(remaining)}


async def run(owner: UUID, apply: bool) -> dict:
    settings = Settings()
    dsn = settings.database_url.get_secret_value()
    if not same_project(dsn, settings.supabase_url):
        raise NotFinalizable()
    conn = await asyncpg.connect(dsn, timeout=5, command_timeout=5, statement_cache_size=0,
                                 ssl="verify-full")
    try:
        return await finalize(conn, owner, apply=apply)
    finally:
        await conn.close(timeout=2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, type=UUID)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-owner", type=UUID)
    args = parser.parse_args()
    if args.apply and args.owner != args.confirm_owner:
        parser.error("--apply requires the same UUID in --confirm-owner")
    try:
        result = asyncio.run(run(args.owner, args.apply))
    except NotFinalizable:
        print('{"code":"account_finalization_blocked"}')
        return 1
    except Exception:
        print('{"code":"account_finalization_unconfirmed"}')
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
