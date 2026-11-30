"""Finalization races and eligibility on a disposable PostgreSQL database."""

import asyncio
from uuid import uuid4

import asyncpg
import pytest

from pixelrag_api.finalize_account import BATCH, NotFinalizable, finalize
from test_postgres_races import cluster, initialized, new_owner, pool, wait_for_waiter


@pytest.fixture
async def owners(pool):
    await pool.execute("alter table storage.objects add column if not exists name text, "
                       "add column if not exists owner_id text")
    owner, other = await new_owner(pool), await new_owner(pool)
    yield owner, other
    await pool.execute("truncate storage.objects")


async def old_freeze(pool, owner):
    await pool.fetchval("select pixelrag_private.freeze_account($1)", owner)
    await pool.execute("""update pixelrag_private.account_write_gates
        set frozen_at=now()-interval '2 hours' where owner_id=$1""", owner)


async def chat(pool, owner, count):
    identity = await pool.fetchval("insert into conversations(owner_id) values($1) returning id", owner)
    await pool.execute("""insert into messages(conversation_id,owner_id,role,status,content)
        select $1,$2,'user','completed','fixture' from generate_series(1,$3::int)""", identity, owner, count)
    return identity


async def test_finalization_is_bounded_and_confirms_auth_absence_separately(pool, owners):
    owner, other = owners
    await chat(pool, owner, BATCH + 1)
    other_chat = await chat(pool, other, 1)
    await pool.execute("""insert into idempotency_requests(owner_id,key,operation,request_sha256,status,response_status)
        values($1,$2,'create_message',repeat('a',64),'failed',502)""", owner, uuid4())
    async with pool.acquire() as conn:
        with pytest.raises(NotFinalizable):
            await finalize(conn, owner, apply=True)
        await old_freeze(pool, owner)
        assert await finalize(conn, owner, apply=False) == {
            "status": "records_remaining", "removed_records": 0,
            "conversations": 1, "messages": BATCH + 1, "requests": 1,
        }
        assert (await finalize(conn, owner, apply=True))["removed_records"] == BATCH + 1
        assert (await finalize(conn, owner, apply=True))["status"] == "ready_for_auth_removal"
        assert (await finalize(conn, owner, apply=True))["removed_records"] == 0
        assert await conn.fetchval("select exists(select from auth.users where id=$1)", owner)
        # Fixture stand-in for the provider's separately authorized Auth admin step.
        await conn.execute("delete from auth.users where id=$1", owner)
        assert (await finalize(conn, owner, apply=False))["status"] == "auth_absent"
        assert not await conn.fetchval("select exists(select from pixelrag_private.account_write_gates where owner_id=$1)", owner)
        assert await conn.fetchval("select count(*) from messages where conversation_id=$1", other_chat) == 1


async def test_finalization_blocks_unresolved_reservations_private_prefixes_and_storage_owners(pool, owners):
    owner, other = owners
    await pool.execute("""insert into idempotency_requests(owner_id,key,operation,request_sha256,status,
        response_status,resource_ids) values($1,$2,'upload_document',repeat('a',64),'failed',502,
        '{"document_id":"unresolved"}')""", owner, uuid4())
    await old_freeze(pool, owner)
    async with pool.acquire() as conn:
        with pytest.raises(NotFinalizable):
            await finalize(conn, owner, apply=True)
        await conn.execute("delete from idempotency_requests where owner_id=$1", owner)
        await conn.execute("insert into storage.objects(bucket_id,name) values('documents',$1)", f"{owner}/noncanonical")
        with pytest.raises(NotFinalizable):
            await finalize(conn, owner, apply=True)
        await conn.execute("delete from storage.objects")
        await conn.execute("insert into storage.objects(bucket_id,name,owner_id) values('other',$1,$2)", str(other), str(owner))
        with pytest.raises(NotFinalizable):
            await finalize(conn, owner, apply=True)
        async with conn.transaction():
            await conn.execute("set local role authenticated")
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await finalize(conn, owner, apply=True)


async def test_new_storage_row_during_finalization_rolls_metadata_back(pool, owners):
    owner, _ = owners
    identity = await chat(pool, owner, 1)
    await old_freeze(pool, owner)
    async with pool.acquire() as blocking, pool.acquire() as operator:
        async with blocking.transaction():
            await blocking.fetchval("select id from messages where conversation_id=$1 for update", identity)
            finishing = asyncio.create_task(finalize(operator, owner, apply=True))
            try:
                await wait_for_waiter(blocking)
                await blocking.execute("insert into storage.objects(bucket_id,name) values('documents',$1)",
                                       f"{owner}/late-write")
            except BaseException:
                finishing.cancel()
                await asyncio.gather(finishing, return_exceptions=True)
                raise
        with pytest.raises(NotFinalizable):
            await finishing
    assert await pool.fetchval("select count(*) from messages where conversation_id=$1", identity) == 1
