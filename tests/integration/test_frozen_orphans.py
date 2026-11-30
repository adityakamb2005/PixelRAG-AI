"""Frozen-account Storage sweep against a disposable PostgreSQL catalog."""
import json
from types import SimpleNamespace
from uuid import uuid4, uuid5

import asyncpg
import httpx
import pytest
from pydantic import SecretStr

from pixelrag_api.gateways import Storage
from pixelrag_api.prune_frozen_orphans import BATCH, NotDrained, sweep
from pixelrag_api.repository import Repository
from test_postgres_races import cluster, initialized, pool, create_upload, new_owner


@pytest.fixture
async def scope(pool):
    await pool.execute("""ALTER TABLE storage.objects ADD COLUMN IF NOT EXISTS name text,
        ADD COLUMN IF NOT EXISTS owner_id text, ADD COLUMN IF NOT EXISTS archived_at timestamptz,
        ADD COLUMN IF NOT EXISTS updated_at timestamptz DEFAULT (now()-interval '2 hours')""")
    owner, other = await new_owner(pool), await new_owner(pool)
    yield owner, other
    await pool.execute("TRUNCATE storage.objects")


async def age_freeze(pool, owner):
    await pool.fetchval("SELECT pixelrag_private.freeze_account($1)", owner)
    await pool.execute("""UPDATE pixelrag_private.account_write_gates
        SET frozen_at=now()-interval '2 hours' WHERE owner_id=$1""", owner)


async def test_sweep_requires_completed_drain_and_quiet_period(pool, scope):
    owner, other = scope
    async with pool.acquire() as conn:
        with pytest.raises(NotDrained):
            await sweep(conn, owner, None)
        await conn.execute("""INSERT INTO idempotency_requests(owner_id,key,operation,request_sha256,
            resource_ids,status,response_status)
            VALUES ($1,$2,'upload_document',repeat('a',64),'{"document_id":"fixture"}','failed',502)""", owner, uuid4())
        await conn.fetchval("SELECT pixelrag_private.freeze_account($1)", owner)
        with pytest.raises(NotDrained):
            await sweep(conn, owner, None)
        await age_freeze(pool, owner)
        with pytest.raises(NotDrained):
            await sweep(conn, owner, None)
        await conn.execute("DELETE FROM idempotency_requests WHERE owner_id=$1", owner)
        await create_upload(Repository(pool), other)
        assert (await sweep(conn, owner, None))["selected"] == 0
        await conn.execute("UPDATE storage.buckets SET public=true WHERE id='documents'")
        try:
            with pytest.raises(NotDrained):
                await sweep(conn, owner, None)
        finally:
            await conn.execute("UPDATE storage.buckets SET public=false WHERE id='documents'")


async def test_scoped_sweep_is_bounded_and_confirms_exact_catalog_absence(pool, scope):
    owner, other = scope
    unrelated_doc = await create_upload(Repository(pool), other)
    doc = uuid4()
    prefix = f"{owner}/{doc}"
    eligible = {
        ("documents", f"{prefix}/original.pdf"),
        ("page-images", f"{prefix}/{uuid5(doc, 'page:1')}.png"),
        *(("retrieval-artifacts", f"{prefix}/{uuid4()}/index.faiss") for _ in range(BATCH)),
    }
    protected = {
        ("documents", f"{other}/{doc}/original.pdf"),
        ("documents", f"{owner}/{unrelated_doc}/original.pdf"),
        ("documents", f"{prefix}/different.pdf"),
        ("page-images", f"{prefix}/{uuid4()}.png"),
    }
    await pool.executemany("INSERT INTO storage.objects(bucket_id,name) VALUES ($1,$2)", sorted(eligible | protected))
    fresh, foreign, archived, duplicate = (f"{owner}/{uuid4()}/original.pdf" for _ in range(4))
    await pool.execute("""INSERT INTO storage.objects(bucket_id,name,owner_id,updated_at,archived_at)
        VALUES ('documents',$1,null,now(),null),('documents',$2,$4,now()-interval '2 hours',null),
               ('documents',$3,null,now()-interval '2 hours',now())""", fresh, foreign, archived, str(other))
    await pool.execute("INSERT INTO storage.objects(bucket_id,name) VALUES ('documents',$1),('documents',$1)", duplicate)
    await age_freeze(pool, owner)

    deleted = set()
    acknowledge_without_delete = True

    async def remove(request):
        bucket = request.url.path.rsplit("/", 1)[-1]
        keys = json.loads(await request.aread())["prefixes"]
        batch = {(bucket, key) for key in keys}
        assert batch <= eligible - deleted
        if not acknowledge_without_delete:
            async with pool.acquire() as other_conn:
                with pytest.raises(asyncpg.LockNotAvailableError):
                    await other_conn.fetchval("""SELECT owner_id FROM pixelrag_private.account_write_gates
                        WHERE owner_id=$1 FOR UPDATE NOWAIT""", owner)
                await other_conn.execute("DELETE FROM storage.objects WHERE bucket_id=$1 AND name=ANY($2::text[])", bucket, keys)
            deleted.update(batch)
        return httpx.Response(200)

    settings = SimpleNamespace(supabase_url="https://fixture.invalid", supabase_service_role_key=SecretStr("fixture"))
    async with pool.acquire() as conn, httpx.AsyncClient(transport=httpx.MockTransport(remove)) as client:
        storage = Storage(settings, client)
        assert (await sweep(conn, owner, None))["selected"] == BATCH
        with pytest.raises(RuntimeError, match="unconfirmed"):
            await sweep(conn, owner, storage)
        acknowledge_without_delete = False
        for expected in (BATCH, len(eligible) - BATCH, 0):
            assert (await sweep(conn, owner, storage))["confirmed_absent"] == expected
    assert deleted == eligible
    assert await pool.fetchval("SELECT count(*) FROM storage.objects") == len(protected) + 5
