"""Frozen account drain against a disposable native PostgreSQL cluster."""
from uuid import uuid4

import pytest

from pixelrag_api.drain_account import BATCH, NotFrozen, drain
from pixelrag_api.repository import Repository
from test_postgres_races import cluster, initialized, pool, create_upload, new_owner, queue


@pytest.fixture
async def repo(pool):
    await pool.execute("ALTER TABLE storage.objects ADD COLUMN IF NOT EXISTS name text")
    yield Repository(pool, 60, 3)
    await pool.execute("TRUNCATE storage.objects")


async def test_drain_requires_committed_frozen_marker(pool, repo):
    owner = await new_owner(pool)
    doc = await create_upload(repo, owner)
    for apply in (False, True):
        with pytest.raises(NotFrozen):
            await drain(repo, owner, apply=apply)
    assert await pool.fetchval("SELECT status FROM documents WHERE id=$1", doc) == "queued"


async def test_drain_keeps_owner_scope_existing_grace_and_pending_evidence(pool, repo):
    owner, other = await new_owner(pool), await new_owner(pool)
    doc = await create_upload(repo, owner)
    active = await queue(pool).claim()
    assert active["document_id"] == doc
    other_doc = await create_upload(repo, other)
    await pool.execute("INSERT INTO conversations(owner_id) VALUES ($1)", owner)
    await pool.execute("""INSERT INTO idempotency_requests(owner_id,key,operation,request_sha256,resource_ids,updated_at)
        VALUES ($1,$2,'upload_document',$3,$4::jsonb,now()-interval '15 minutes')""",
        owner, uuid4(), "a"*64, '{"document_id":"fixture"}')
    for account, bucket in [(owner, "documents"), (other, "documents"), (owner, "unrelated")]:
        await pool.execute("INSERT INTO storage.objects(bucket_id,name) VALUES ($1,$2)", bucket, f"{account}/{doc}/original.pdf")
    await pool.fetchval("SELECT pixelrag_private.freeze_account($1)", owner)
    inspected = await drain(repo, owner, apply=False)
    assert inspected["batch_selected"] == inspected["documents"] == inspected["active_jobs"] == 1
    assert inspected["pending_requests"] == inspected["unresolved_uploads"] == inspected["stale_upload_reservations"] == 1
    assert inspected["owned_prefix_objects"] == inspected["conversations"] == 1
    assert inspected["accepted_deletions"] == 0 and inspected["auth_finalization"] == "requires_separate_review"
    assert await pool.fetchval("SELECT status FROM documents WHERE id=$1", doc) == "processing"
    applied = await drain(repo, owner, apply=True)
    assert applied["accepted_deletions"] == applied["documents"] == applied["active_jobs"] == 1
    job = await pool.fetchrow("SELECT id,available_at>clock_timestamp() AS delayed FROM processing_jobs WHERE kind='delete' AND document_id=$1", doc)
    assert job["delayed"]
    assert (await drain(repo, owner, apply=True, retry_failed=True))["batch_selected"] == 0
    assert await pool.fetchval("SELECT status FROM documents WHERE id=$1", other_doc) == "queued"
    assert await pool.fetchval("SELECT count(*) FROM auth.users") == 2
    # Only an explicitly requested retry may create another job after terminal failure.
    await pool.execute("UPDATE processing_jobs SET status='failed',attempt=1,finished_at=now() WHERE id=$1", job["id"])
    assert (await drain(repo, owner, apply=True, retry_failed=True))["batch_selected"] == 0
    await pool.execute("UPDATE processing_jobs SET available_at=now() WHERE id=$1", job["id"])
    blocked = await drain(repo, owner, apply=True)
    assert blocked["batch_selected"] == 0 and blocked["deleting_without_active_job"] == 1
    assert (await drain(repo, owner, apply=True, retry_failed=True))["accepted_deletions"] == 1
    assert (await drain(repo, owner, apply=True, retry_failed=True))["batch_selected"] == 0
    await pool.execute("""UPDATE processing_jobs SET status='failed',finished_at=now()
        WHERE owner_id=$1 AND kind='delete' AND status='queued'""", owner)
    # The earlier terminal attempt cannot authorize retry of this newer unstarted job.
    assert (await drain(repo, owner, apply=True, retry_failed=True))["batch_selected"] == 0


async def test_drain_limits_each_batch_and_never_finalizes_auth(pool, repo):
    owner = await new_owner(pool)
    await pool.execute("""WITH ids AS MATERIALIZED (SELECT gen_random_uuid() AS doc FROM generate_series(1,$2::int))
        INSERT INTO documents (id,owner_id,title,filename,byte_size,sha256,storage_path)
        SELECT doc,$1,'fixture','fixture.pdf',1,repeat('a',64),$1::uuid || '/' || doc || '/original.pdf' FROM ids""",
        owner, BATCH+1)
    await pool.fetchval("SELECT pixelrag_private.freeze_account($1)", owner)
    for n in (BATCH, 1, 0):
        assert (await drain(repo, owner, apply=True))["accepted_deletions"] == n
    assert await pool.fetchval("SELECT count(*) FROM processing_jobs WHERE owner_id=$1 AND kind='delete'", owner) == BATCH+1
    empty = await new_owner(pool)
    await pool.fetchval("SELECT pixelrag_private.freeze_account($1)", empty)
    result = await drain(repo, empty, apply=True)
    assert result["documents"] == result["owned_prefix_objects"] == result["active_jobs"] == 0
    assert result["auth_finalization"] == "requires_separate_review"
    assert await pool.fetchval("SELECT id FROM auth.users WHERE id=$1", empty) == empty


@pytest.mark.parametrize("retry_failed", [False, True])
async def test_drain_rechecks_selected_attempt_after_concurrent_delete(pool, repo, monkeypatch, retry_failed):
    owner = await new_owner(pool)
    doc = await create_upload(repo, owner)
    await pool.fetchval("SELECT pixelrag_private.freeze_account($1)", owner)

    async def failed_delete():
        await repo.delete_document(owner, doc)
        return await pool.fetchval("""UPDATE processing_jobs SET status='failed', attempt=1, finished_at=now(),
            error_code='FAILED_FIXTURE' WHERE owner_id=$1 AND document_id=$2 AND kind='delete'
            AND status='queued' RETURNING id""", owner, doc)

    previous = await failed_delete() if retry_failed else None
    original = repo.schedule_account_deletion

    async def schedule(selected_owner, selected_doc, failed_id):
        assert (selected_owner, selected_doc, failed_id) == (owner, doc, previous)
        current = await failed_delete()
        assert current is not None and current != previous
        return await original(selected_owner, selected_doc, failed_id)

    monkeypatch.setattr(repo, "schedule_account_deletion", schedule)
    result = await drain(repo, owner, apply=True, retry_failed=retry_failed)
    assert result["batch_selected"] == 1 and result["accepted_deletions"] == 0
    assert result["deleting_without_active_job"] == 1
