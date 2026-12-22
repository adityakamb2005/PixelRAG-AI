"""Opt-in native PostgreSQL races. This module only connects to its own new cluster."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import secrets
import socket
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest

from pixelrag_api.errors import APIError
from pixelrag_api.repository import Repository
from pixelrag_api.worker import LostLease, Queue


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


@pytest.fixture(scope="module")
def cluster(tmp_path_factory):
    binaries = os.environ.get("PIXELRAG_TEST_PG_BIN")
    if not binaries:
        pytest.skip("Set PIXELRAG_TEST_PG_BIN to run the native PostgreSQL races")
    work = tmp_path_factory.mktemp("native-postgres")
    data = work / "data"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}

    def run(tool, *args):
        exe = Path(binaries).resolve(strict=True) / (tool + (".exe" if os.name == "nt" else ""))
        subprocess.run([str(exe), *args], cwd=work, env=env, check=True, timeout=45,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    password = secrets.token_urlsafe(32)
    role = "test_" + uuid4().hex
    pwfile = work / "bootstrap-password"
    try:
        with os.fdopen(os.open(pwfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as file:
            file.write(password + "\n")
        run("initdb", "-D", data, "-U", role, "--pwfile", pwfile, "-A", "scram-sha-256",
            "--no-sync", "--locale=C", "-E", "UTF8")
    finally:
        pwfile.unlink(missing_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with (data / "postgresql.conf").open("a", encoding="ascii") as file:
        file.write(f"\nlisten_addresses='127.0.0.1'\nport={port}\nunix_socket_directories=''\n"
                   "max_connections=12\nshared_buffers='16MB'\n")
    try:
        run("pg_ctl", "-D", data, "-l", work / "postgres.log", "-t", "30", "-w", "start")
        yield dict(host="127.0.0.1", port=port, user=role, password=password,
                   database="postgres", ssl=False, command_timeout=8, timeout=5)
    finally:
        if (data / "postmaster.pid").exists():
            run("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")


@pytest.fixture(scope="module")
def initialized(cluster):
    async def migrate():
        conn = await asyncpg.connect(**cluster)
        try:
            await conn.execute((HERE / "supabase-stubs.sql").read_text())
            for migration in sorted((ROOT / "infrastructure/migrations").glob("*.sql")):
                await conn.execute(migration.read_text(encoding="utf-8"))
        finally:
            await conn.close()
    asyncio.run(migrate())
    return cluster


@pytest.fixture
async def pool(initialized):
    async with asyncpg.create_pool(**initialized, min_size=2, max_size=5) as connections:
        yield connections
    # Finish closing all test sessions before taking the exclusive cleanup locks.
    # Truncation writes fresh relation files and can be slow on Windows.
    cleanup = await asyncpg.connect(**initialized)
    try:
        await cleanup.execute("TRUNCATE auth.users CASCADE", timeout=30)
    finally:
        await cleanup.close(timeout=5)


async def create_upload(repo, owner):
    doc, key = uuid4(), uuid4()
    assert await repo.reserve(owner, "upload_document", key, "a" * 64, {"document_id": str(doc)}) is None
    await repo.create_document(owner, doc, "Fixture", "fixture.pdf", 1, "a" * 64, key, 1000)
    return doc


async def new_owner(pool):
    owner = uuid4()
    await pool.execute("INSERT INTO auth.users VALUES ($1)", owner)
    return owner


class HeldConnection:
    """Keep a production queue/repository transaction inside a test-owned outer one."""
    def __init__(self, connection):
        self.connection = connection
        self.fetchrow = connection.fetchrow

    @asynccontextmanager
    async def acquire(self):
        yield self.connection


def queue(pool):
    return Queue(pool, SimpleNamespace(job_lease_seconds=30))


async def wait_for_waiter(holder):
    async with asyncio.timeout(5):
        while not await holder.fetchval("""
            SELECT EXISTS(SELECT FROM pg_stat_activity a WHERE a.datname=current_database()
            AND pg_backend_pid()=ANY(pg_blocking_pids(a.pid)))"""):
            await asyncio.sleep(0.01)


async def test_simultaneous_claims_skip_locked_and_reclaim_after_worker_exit(pool):
    repo, owner = Repository(pool), await new_owner(pool)
    first, second = await create_upload(repo, owner), await create_upload(repo, owner)
    async with pool.acquire() as session, session.transaction():
        a = await queue(HeldConnection(session)).claim()
        b = await asyncio.wait_for(queue(pool).claim(), 3)
        assert {a["document_id"], b["document_id"]} == {first, second}
        assert await queue(pool).claim() is None
    await pool.execute("UPDATE processing_jobs SET lease_expires_at=clock_timestamp() WHERE id=$1", a["id"])
    claims = await asyncio.gather(queue(pool).claim(), queue(pool).claim())
    reclaimed, = [j for j in claims if j is not None]
    assert reclaimed["id"] == a["id"] and reclaimed["attempt"] == 2
    assert reclaimed["lease_token"] != a["lease_token"]
    with pytest.raises(LostLease):
        await queue(pool).fail(a, "STALE_ATTEMPT")
    await queue(pool).fail(reclaimed, "TEST_RETRY")
    assert await queue(pool).claim() is None
    assert await pool.fetchval("SELECT available_at > clock_timestamp() FROM processing_jobs WHERE id=$1", a["id"])


async def test_expiry_during_document_lock_wait_fences_heartbeat(pool):
    owner = await new_owner(pool)
    doc = await create_upload(Repository(pool), owner)
    job = await queue(pool).claim()
    async with pool.acquire() as holder:
        async with holder.transaction():
            await holder.execute("SELECT FROM documents WHERE id=$1 FOR UPDATE", doc)
            heartbeat = asyncio.create_task(queue(pool).heartbeat(job))
            await wait_for_waiter(holder)
            # The blocked transaction began before this instant; release after expiry.
            await holder.execute("UPDATE processing_jobs SET lease_expires_at=clock_timestamp() WHERE id=$1", job["id"])
        with pytest.raises(LostLease):
            await heartbeat
    assert await pool.fetchval("SELECT lease_expires_at <= clock_timestamp() FROM processing_jobs WHERE id=$1", job["id"])


async def test_delete_wins_while_publication_waits_for_document_lock(pool):
    owner = await new_owner(pool)
    doc = await create_upload(Repository(pool), owner)
    job = await queue(pool).claim()
    async with pool.acquire() as holder, holder.transaction():
        await holder.execute("SELECT FROM documents WHERE id=$1 FOR UPDATE", doc)
        publish = asyncio.create_task(queue(pool).publish(job, {}, []))
        await wait_for_waiter(holder)
        # Nested repository transaction takes the already-owned row lock.
        await Repository(HeldConnection(holder)).delete_document(owner, doc)
    with pytest.raises(LostLease):
        await publish
    assert await pool.fetchval("SELECT status='deleting' AND index_version IS NULL FROM documents WHERE id=$1", doc)
    assert await pool.fetchval("SELECT count(*) FROM processing_jobs WHERE document_id=$1 AND kind='delete'", doc) == 1


async def test_simultaneous_idempotency_reservations_have_one_winner(pool):
    owner, key, repo = await new_owner(pool), uuid4(), Repository(pool)
    args = owner, "upload_document", key, "b" * 64, {"document_id": str(uuid4())}
    outcomes = await asyncio.gather(repo.reserve(*args), repo.reserve(*args), return_exceptions=True)
    assert outcomes.count(None) == 1
    conflict, = [item for item in outcomes if isinstance(item, APIError)]
    assert conflict.status == 409
    assert await repo.finish(owner, "upload_document", key, {"fixture": True}, 202, args[4])
    assert await repo.reserve(*args) == {"fixture": True}
