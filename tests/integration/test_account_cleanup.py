"""Offboarding admission control on disposable native PostgreSQL connections."""
import asyncio
from uuid import uuid4

import asyncpg
import pytest

from pixelrag_api.repository import Repository
from pixelrag_api.worker import LostLease
from test_postgres_races import (
    ROOT, cluster, initialized, pool, create_upload, new_owner, queue, wait_for_waiter,
)


async def freeze(conn, owner):
    return await conn.fetchval('select pixelrag_private.freeze_account($1)', owner)


async def reserve(pool, owner):
    return await Repository(pool).reserve(owner, 'upload_document', uuid4(), 'a' * 64, {'document_id': uuid4()})


async def test_freeze_waits_for_accepted_write_and_then_fences_an_existing_session(pool):
    owner, other = await new_owner(pool), await new_owner(pool)
    async with pool.acquire() as writer:
        async with writer.transaction():
            await writer.execute('set local role service_role')
            await writer.execute('insert into conversations(owner_id) values($1)', owner)
            freezing = asyncio.create_task(freeze(pool, owner))
            await wait_for_waiter(writer)
            await reserve(pool, other)
        frozen_at = await freezing
        assert frozen_at == await freeze(pool, owner)
        with pytest.raises(asyncpg.PostgresError) as blocked:
            async with writer.transaction():
                await writer.execute('set local role service_role')
                await writer.execute('insert into conversations(owner_id) values($1)', owner)
        assert blocked.value.sqlstate == 'PR001'
    assert await pool.fetchval('select count(*) from conversations where owner_id=$1', owner) == 1


async def test_admission_waiting_behind_new_freeze_rolls_back(pool):
    owner = await new_owner(pool)
    async with pool.acquire() as operator:
        async with operator.transaction():
            await freeze(operator, owner)
            entering = asyncio.create_task(reserve(pool, owner))
            await wait_for_waiter(operator)
        with pytest.raises(asyncpg.PostgresError) as blocked:
            await entering
        assert blocked.value.sqlstate == 'PR001'
    assert await pool.fetchval('select count(*) from idempotency_requests where owner_id=$1', owner) == 0


async def test_freeze_denies_stale_worker_and_queued_ingest_but_allows_delete_jobs(pool):
    owner = await new_owner(pool)
    repo = Repository(pool)
    processing = await create_upload(repo, owner)
    queues = queue(pool)
    active = await queues.claim()
    pending = await create_upload(repo, owner)
    await freeze(pool, owner)

    with pytest.raises(LostLease):
        await queues.heartbeat(active)
    with pytest.raises(LostLease):
        await queues.publish(active, {}, [])
    assert await queues.claim() is None
    # The immediately available, never-started job can be fully drained.
    assert (await repo.delete_document(owner, pending)).status == 'deleting'
    deleting = await queues.claim()
    assert deleting['document_id'] == pending and deleting['kind'] == 'delete'
    await queues.delete(deleting)
    assert not await pool.fetchval('select exists(select from documents where id=$1)', pending)
    assert (await repo.delete_document(owner, processing)).status == 'deleting'
    assert await queues.claim() is None  # The active build still retains its late-write grace.


@pytest.mark.parametrize('role', ['anon', 'authenticated', 'service_role'])
async def test_freeze_privileges_are_operator_only(pool, role):
    permissions = await pool.fetchrow("""select
        has_schema_privilege($1,'pixelrag_private','usage') as schema_access,
        has_function_privilege($1,'pixelrag_private.freeze_account(uuid)','execute') as freeze,
        has_function_privilege($1,'pixelrag_private.admit_write(uuid)','execute') as admit,
        has_table_privilege($1,'pixelrag_private.account_write_gates','select') as gate_read,
        has_table_privilege($1,'pixelrag_private.account_write_gates','insert,update,delete,truncate,trigger') as gate_write
        """, role)
    assert not permissions['freeze'] and not permissions['gate_write']
    for name in ('schema_access', 'admit', 'gate_read'):
        assert permissions[name] is (role == 'service_role')


async def test_native_catalog_accepts_migration_and_rejects_search_path_drift(pool):
    verify = (ROOT / "scripts/verify-database.sql").read_text(encoding="utf-8")
    async with pool.acquire() as conn:
        await conn.execute(verify)
        with pytest.raises(asyncpg.RaiseError, match="write gate function security"):
            async with conn.transaction():
                await conn.execute("alter function pixelrag_private.admit_write(uuid) set search_path to public")
                await conn.execute(verify)
        await conn.execute(verify)
