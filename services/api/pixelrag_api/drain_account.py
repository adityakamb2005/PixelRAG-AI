"""Schedule one batch of normal document deletions for an already frozen account."""
import argparse
import asyncio
import json
from uuid import UUID

import asyncpg

from .config import Settings
from .prune_indexes import same_project
from .repository import Repository


BATCH = 16


class NotFrozen(Exception):
    pass


async def drain(repo: Repository, owner: UUID, *, apply: bool, retry_failed: bool = False) -> dict:
    async with asyncio.timeout(20), repo.pool.acquire() as guard, guard.transaction(isolation="read_committed"):
        await guard.execute("SET LOCAL row_security=off")
        frozen = await guard.fetchval(
            """SELECT frozen_at FROM pixelrag_private.account_write_gates
               WHERE owner_id=$1 FOR SHARE""", owner)
        if frozen is None:
            raise NotFrozen()
        # Each deletion commits independently on the repository's second connection.
        # The guard connection keeps the frozen marker locked until the report is built.
        candidates = await guard.fetch("""
            SELECT d.id, CASE WHEN d.status='deleting' THEN last_delete.id END AS failed_delete_id
            FROM public.documents d LEFT JOIN LATERAL (
                    SELECT j.id, j.status, j.attempt, j.available_at
                    FROM public.processing_jobs j WHERE j.owner_id=d.owner_id AND j.document_id=d.id
                    AND j.kind='delete' ORDER BY j.created_at DESC, j.id DESC LIMIT 1
            ) last_delete ON d.status='deleting' AND $2
            WHERE d.owner_id=$1 AND (
                d.status <> 'deleting' OR ($2 AND last_delete.status='failed' AND last_delete.attempt>0
                AND last_delete.available_at <= clock_timestamp() AND NOT EXISTS (
                    SELECT FROM public.processing_jobs j WHERE j.owner_id=d.owner_id AND j.document_id=d.id
                    AND j.kind='delete' AND j.status IN ('queued','rendering','embedding','indexing')
                )))
            ORDER BY (d.status='deleting'), d.id LIMIT $3""", owner, retry_failed, BATCH)
        accepted = 0
        if apply:
            for row in candidates:
                if await repo.schedule_account_deletion(owner, row["id"], row["failed_delete_id"]):
                    accepted += 1
        counts = await guard.fetchrow("""
            SELECT (SELECT count(*) FROM public.documents WHERE owner_id=$1) AS documents,
                   (SELECT count(*) FROM public.processing_jobs WHERE owner_id=$1 AND
                      status IN ('queued','rendering','embedding','indexing')) AS active_jobs,
                   (SELECT count(*) FROM public.processing_jobs WHERE owner_id=$1 AND
                      status IN ('rendering','embedding','indexing') AND lease_expires_at<clock_timestamp()) AS expired_leases,
                   (SELECT count(*) FROM public.documents d WHERE d.owner_id=$1 AND d.status='deleting' AND NOT EXISTS (
                      SELECT FROM public.processing_jobs j WHERE j.owner_id=d.owner_id AND j.document_id=d.id
                      AND j.kind='delete' AND j.status IN ('queued','rendering','embedding','indexing')
                    )) AS deleting_without_active_job,
                   (SELECT count(*) FROM public.idempotency_requests WHERE owner_id=$1) AS retained_requests,
                   (SELECT count(*) FROM public.idempotency_requests WHERE owner_id=$1 AND status='in_progress') AS pending_requests,
                   (SELECT count(*) FROM public.idempotency_requests WHERE owner_id=$1 AND operation='upload_document'
                      AND status IN ('in_progress','failed') AND resource_ids ? 'document_id') AS unresolved_uploads,
                   (SELECT count(*) FROM public.idempotency_requests WHERE owner_id=$1 AND operation='upload_document'
                      AND status IN ('in_progress','failed') AND resource_ids ? 'document_id'
                      AND updated_at<clock_timestamp()-interval '10 minutes') AS stale_upload_reservations,
                   (SELECT count(*) FROM public.conversations WHERE owner_id=$1) AS conversations,
                   (SELECT count(*) FROM storage.objects WHERE bucket_id IN ('documents','page-images','retrieval-artifacts')
                      AND starts_with(name,$2)) AS owned_prefix_objects""", owner, f"{owner}/")
        return {"mode": "apply" if apply else "inspect", "batch_selected": len(candidates),
                "accepted_deletions": accepted, **dict(counts), "auth_finalization": "requires_separate_review"}


async def run(owner: UUID, apply: bool, retry_failed: bool) -> dict:
    settings = Settings()
    dsn = settings.database_url.get_secret_value()
    if apply and not same_project(dsn, settings.supabase_url):
        raise ValueError("Database project cannot be verified")
    async with asyncpg.create_pool(
        dsn, min_size=1, max_size=2, timeout=5, command_timeout=4, statement_cache_size=0,
        ssl="verify-full" if apply else None, server_settings={
            "row_security": "off", "statement_timeout": "3s", "lock_timeout": "500ms",
        },
    ) as pool:
        repo = Repository(pool, settings.ai_build_timeout_seconds, settings.job_max_attempts)
        return await drain(repo, owner, apply=apply, retry_failed=retry_failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--retry-failed", action="store_true")
    args = parser.parse_args()
    try:
        report = asyncio.run(run(UUID(args.owner), args.apply, args.retry_failed))
    except NotFrozen:
        print('{"code":"frozen_account_required"}')
        return 1
    except Exception:
        print('{"code":"drain_unconfirmed"}')
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
