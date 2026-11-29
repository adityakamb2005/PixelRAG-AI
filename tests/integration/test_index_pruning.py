"""Retired index pruning on a private disposable cluster and an HTTP Storage fixture."""
import json
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import httpx
import pytest
from pydantic import SecretStr

from pixelrag_api.gateways import Storage
from pixelrag_api.prune_indexes import BATCH, BUCKET, NotEligible, prune, same_project
from test_postgres_races import cluster, initialized, new_owner, pool


@pytest.fixture
async def ready(pool):
    await pool.execute("ALTER TABLE storage.objects ADD COLUMN IF NOT EXISTS name text")
    owner, doc, version = await new_owner(pool), uuid4(), uuid4()
    await pool.execute("""INSERT INTO documents
        (id, owner_id, title, filename, byte_size, sha256, storage_path, status, page_count, index_version, pipeline_fingerprint)
        VALUES ($1,$2,'fixture','fixture.pdf',1,$3,$4,'ready',1,$5,'fixture')""",
        doc, owner, "a"*64, f"{owner}/{doc}/original.pdf", version)
    yield owner, doc, version
    await pool.execute("TRUNCATE storage.objects")


async def add_conversation(pool, owner, doc):
    chat = await pool.fetchval("INSERT INTO conversations(owner_id) VALUES ($1) RETURNING id", owner)
    await pool.execute("INSERT INTO conversation_documents VALUES ($1,$2,$3)", chat, doc, owner)
    return chat


async def test_prune_exact_owned_batch_preserves_all_references_and_holds_lock_through_http(pool, ready):
    owner, doc, current = ready
    cited, page = uuid4(), uuid4()
    chat = await add_conversation(pool, owner, doc)
    message = await pool.fetchval("""INSERT INTO messages(conversation_id,owner_id,role,status,content,answer_status)
        VALUES ($1,$2,'assistant','completed','fixture','grounded') RETURNING id""", chat, owner)
    await pool.execute("""INSERT INTO document_pages(id,document_id,owner_id,page_number,image_path,width,height,image_sha256)
        VALUES ($1,$2,$3,1,$4,1,1,$5)""", page, doc, owner, f"{owner}/{doc}/{page}.png", "b"*64)
    await pool.execute("""INSERT INTO citations(message_id,conversation_id,owner_id,document_id,page_id,label,score,index_version)
        VALUES ($1,$2,$3,$4,$5,1,1,$6)""", message, chat, owner, doc, page, cited)
    prefix = f"{owner}/{doc}"
    protected = [f"{prefix}/{v}/{name}" for v in (current, cited) for name in ("index.faiss","manifest.json")]
    protected.extend([f"{uuid4()}/{doc}/{uuid4()}/index.faiss", f"{owner}/{uuid4()}/{uuid4()}/index.faiss",
                      f"{prefix}/invalid/index.faiss", f"{prefix}/{uuid4()}/index.faiss.extra"])
    eligible = {f"{prefix}/{uuid4()}/index.faiss" for _ in range(BATCH)}
    eligible.add(f"{prefix}/{uuid4()}/manifest.json")
    await pool.executemany("INSERT INTO storage.objects(bucket_id,name) VALUES ($1,$2)",
                           [(BUCKET, k) for k in [*protected, *eligible]] + [("page-images", k) for k in eligible])
    deleted = set()
    async def remove(request):
        assert request.method == "DELETE" and request.url.path == "/storage/v1/object/retrieval-artifacts"
        keys = json.loads(await request.aread())["prefixes"]
        assert set(keys) <= eligible - deleted and 0 < len(keys) <= BATCH
        async with pool.acquire() as other:
            with pytest.raises(asyncpg.LockNotAvailableError):
                await other.fetchval("SELECT id FROM documents WHERE id=$1 FOR SHARE NOWAIT", doc)
            await other.execute("DELETE FROM storage.objects WHERE bucket_id=$1 AND name=ANY($2::text[])", BUCKET, keys)
        deleted.update(keys)
        return httpx.Response(200)
    settings = SimpleNamespace(supabase_url="https://fixture.invalid", supabase_service_role_key=SecretStr("fixture"))
    async with pool.acquire() as conn, httpx.AsyncClient(transport=httpx.MockTransport(remove)) as client:
        storage = Storage(settings, client)
        assert (await prune(conn, owner, doc, None)) == {"mode":"inspect","selected":BATCH,"confirmed_absent":0}
        assert not deleted
        for n in (BATCH, 1, 0):
            assert await prune(conn, owner, doc, storage) == {"mode":"apply","selected":n,"confirmed_absent":n}
    assert deleted == eligible
    assert set(await pool.fetchval("SELECT array_agg(name) FROM storage.objects WHERE bucket_id=$1", BUCKET)) == set(protected)
    assert await pool.fetchval("SELECT count(*) FROM storage.objects WHERE bucket_id='page-images'") == len(eligible)


async def test_prune_refuses_busy_wrong_owner_or_tombstoned_document(pool, ready):
    owner, doc, _ = ready
    async with pool.acquire() as conn:
        with pytest.raises(NotEligible):
            await prune(conn, uuid4(), doc, None)
        await conn.execute("INSERT INTO processing_jobs(owner_id,document_id) VALUES ($1,$2)", owner, doc)
        with pytest.raises(NotEligible):
            await prune(conn, owner, doc, None)
        await conn.execute("DELETE FROM processing_jobs WHERE document_id=$1", doc)
        chat = await add_conversation(pool, owner, doc)
        await conn.execute("INSERT INTO messages(conversation_id,owner_id,role,status) VALUES ($1,$2,'assistant','pending')", chat, owner)
        with pytest.raises(NotEligible):
            await prune(conn, owner, doc, None)
        await conn.execute("DELETE FROM messages WHERE conversation_id=$1", chat)
        await conn.execute("UPDATE documents SET status='deleting' WHERE id=$1", doc)
        with pytest.raises(NotEligible):
            await prune(conn, owner, doc, None)


async def test_successful_http_status_with_retained_catalog_entry_is_unconfirmed(pool, ready):
    owner, doc, _ = ready
    await pool.execute("INSERT INTO storage.objects(bucket_id,name) VALUES ($1,$2)",
                       BUCKET, f"{owner}/{doc}/{uuid4()}/index.faiss")
    settings = SimpleNamespace(supabase_url="https://fixture.invalid", supabase_service_role_key=SecretStr("fixture"))
    async with pool.acquire() as conn, httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        with pytest.raises(RuntimeError, match="unconfirmed"):
            await prune(conn, owner, doc, Storage(settings, client))
        assert (await prune(conn, owner, doc, None))["selected"] == 1


def test_apply_binds_direct_or_pooler_database_to_storage_project():
    ref = "a" * 20
    direct = f"postgresql://postgres@db.{ref}.supabase.co/postgres"
    pooler = f"postgresql://postgres.{ref}@aws-0-region.pooler.supabase.com:5432/postgres"
    origin = f"https://{ref}.supabase.co"
    assert same_project(direct, origin) and same_project(pooler, origin)
    for db, url in [(direct, origin.replace(ref, "b"*20)), (direct, origin.replace("https:", "http:")),
                    (direct+"?host=elsewhere", origin), (pooler.replace("pooler.supabase.com", "elsewhere.invalid"), origin),
                    (direct + "?dbname=other", origin),
                    (direct.replace(".co/postgres", ".co:5432,other.invalid/postgres"), origin),
                    (pooler, origin + "/other-project")]:
        assert not same_project(db, url)
