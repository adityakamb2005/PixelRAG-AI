"""Real asyncpg/SQL workflow; auth, storage and AI below are TEST DOUBLES.

PGlite serializes one connection: these tests cannot prove cross-connection races.
No mock embedding/provider output is real retrieval or AVL milestone evidence.
"""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4, uuid5

import asyncpg
import httpx
import pytest

from pixelrag_api.config import Settings
from pixelrag_api.errors import APIError
from pixelrag_api.main import OwnerRateLimit, create_app
from pixelrag_api.models import Question
from pixelrag_api.repository import Repository, digest
from pixelrag_api.worker import LostLease, Queue, Worker


class MockStorage:
    def __init__(self):
        self.objects = {}
        self.uploads = 0

    async def upload(self, key, stream):
        stream.seek(0)
        self.objects[("documents", key)] = stream.read()
        self.uploads += 1

    async def sign(self, bucket, key, content_type):
        assert (bucket, key) in self.objects
        return {"url": "https://mock-storage.invalid/private", "expires_at": datetime.now(timezone.utc) + timedelta(seconds=300), "content_type": content_type}

    async def delete_keys(self, bucket, keys):
        for key in keys:
            self.objects.pop((bucket, key), None)

    async def purge(self, owner, document):
        for ref in list(self.objects):
            if ref[1].startswith(f"{owner}/{document}/"):
                del self.objects[ref]

    async def read_json(self, bucket, key):
        return json.loads(self.objects[(bucket, key)])

    async def verify_object(self, bucket, key, checksum, maximum):
        value = self.objects[(bucket, key)]
        assert 0 < len(value) <= maximum
        assert hashlib.sha256(value).hexdigest() == checksum


class MockAuth:
    async def verify(self, token):
        return UUID(token)


class MockAI:
    def __init__(self, storage):
        self.storage = storage
        self.last_hit = None
        self.calls = []

    async def call(self, route, payload, timeout=90):
        self.calls.append(route)
        owner = str(payload["owner_id"])
        if route.endswith("/build"):
            doc, version = str(payload["document_id"]), str(payload["index_version"])
            page = str(uuid5(UUID(doc), "page:1"))
            image = {"bucket": "page-images", "key": f"{owner}/{doc}/{page}.png"}
            image_bytes, vector_bytes = b"mock-image-not-a-real-PDF-render", b"mock-vector-not-a-real-index"
            self.storage.objects[(image["bucket"], image["key"])] = image_bytes
            index = {"document_id": doc, "index_version": version, "pipeline_fingerprint": "mock-pipeline"}
            page_data = {"id": page, "document_id": doc, "page_number": 1, "width": 100, "height": 100, "image": image}
            manifest_ref = {"bucket": "retrieval-artifacts", "key": f"{owner}/{doc}/{version}/manifest.json"}
            vector_key = f"{owner}/{doc}/{version}/index.faiss"
            manifest = {"schema_version": 1, "owner_id": owner, "source_sha256": payload["sha256"], "index": index,
                        "pages": [page_data | {"image_sha256": hashlib.sha256(image_bytes).hexdigest()}],
                        "vectors": {"count": 1, "dimension": 2048, "key": vector_key, "sha256": hashlib.sha256(vector_bytes).hexdigest()}}
            self.storage.objects[("retrieval-artifacts", vector_key)] = vector_bytes
            self.storage.objects[(manifest_ref["bucket"], manifest_ref["key"])] = json.dumps(manifest).encode()
            return {"index": index, "pages": [page_data], "manifest": manifest_ref}
        if route.endswith("/retrieve"):
            index = payload["indexes"][0]
            doc = str(index["document_id"])
            page = str(uuid5(UUID(doc), "page:1"))
            self.last_hit = {"id": str(uuid4()), "document_id": doc, "page_id": page, "page_number": 1, "rank": 1,
                             "index_version": str(index["index_version"]), "image": {"bucket": "page-images", "key": f"{owner}/{doc}/{page}.png"}, "score": 0.9}
            return {"hits": [self.last_hit]}
        return {"content": "MOCK transport answer for SQL integration only.", "answer_status": "grounded", "citation_ids": [self.last_hit["id"]], "model": "mock-only"}


@pytest.fixture
async def system():
    url = os.environ["PIXELRAG_RUNTIME_DATABASE_URL"]
    pool = await asyncpg.create_pool(url, min_size=1, max_size=1, ssl=False, timeout=10, command_timeout=10)
    owner, foreign = uuid4(), uuid4()
    await pool.execute("INSERT INTO auth.users(id) VALUES($1),($2)", owner, foreign)
    settings = Settings(_env_file=None, database_url=url, supabase_url="https://example.supabase.co",
                        supabase_service_role_key="mock-server-only-key", supabase_jwt_issuer="https://example.supabase.co/auth/v1",
                        supabase_jwks_url="https://example.supabase.co/auth/v1/.well-known/jwks.json", ai_service_url="http://ai:8001",
                        ai_service_token="mock-internal-key-12345678901234567890")
    repo, storage = Repository(pool), MockStorage()
    ai = MockAI(storage)
    queue = Queue(pool, settings)
    app = create_app(settings, {"config": settings, "repo": repo, "storage": storage, "ai": ai, "auth": MockAuth(), "rate": OwnerRateLimit(1000)})
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Authorization": f"Bearer {owner}"}) as client:
        yield pool, owner, foreign, repo, storage, ai, queue, client
    await pool.execute("DELETE FROM documents WHERE owner_id=ANY($1::uuid[])", [owner, foreign])
    await pool.execute("DELETE FROM conversations WHERE owner_id=ANY($1::uuid[])", [owner, foreign])
    await pool.execute("DELETE FROM idempotency_requests WHERE owner_id=ANY($1::uuid[])", [owner, foreign])
    await pool.execute("DELETE FROM auth.users WHERE id=ANY($1::uuid[])", [owner, foreign])
    # PGlite's wire bridge does not complete asyncpg's Terminate handshake.
    # Test-only immediate close avoids treating that emulation limit as SQL failure.
    pool.terminate()


async def upload(client, key=None):
    return await client.post("/v1/documents", files={"file": ("test.pdf", b"%PDF-mock-header", "application/pdf")}, headers={"Idempotency-Key": str(key or uuid4())})


def test_public_paths_methods_operation_ids_and_success_codes_match_canonical_contract():
    actual = create_app().openapi()["paths"]
    expected = json.loads(os.environ["PIXELRAG_EXPECTED_PUBLIC_OPERATIONS"])
    public = {(path, method, value["operationId"]) for path, methods in actual.items()
              for method, value in methods.items() if "operationId" in value}
    assert public == {(op["path"], op["method"], op["id"]) for op in expected}
    for operation in expected:
        assert set(operation["success"]) <= actual[operation["path"]][operation["method"]]["responses"].keys()
    assert not any(path.startswith("/internal/") for path in actual)


async def test_actual_sql_api_upload_queue_chat_citations_and_delete_with_mock_ai_storage(system):
    pool, owner, foreign, repo, storage, ai, queue, client = system
    key = uuid4()
    accepted = await upload(client, key)
    assert accepted.status_code == 202, accepted.text
    doc = accepted.json()["document"]["id"]
    replay = await upload(client, key)
    assert replay.status_code == 202 and replay.json() == accepted.json()
    assert storage.uploads == 1
    assert (await client.get(f"/v1/documents/{doc}", headers={"Authorization": f"Bearer {foreign}"})).status_code == 404
    assert (await client.get("/v1/documents", headers={"Authorization": f"Bearer {foreign}"})).json()["items"] == []
    job = await queue.claim()
    assert job["document_id"] == UUID(doc) and job["attempt"] == 1
    await Worker(queue, ai, storage).process(job)
    ready = await client.get(f"/v1/documents/{doc}")
    assert ready.json()["status"] == "ready", ready.text
    created = await client.post("/v1/conversations", json={"document_ids": [doc]})
    assert created.status_code == 201, created.text
    conversation = created.json()["id"]
    ask_key = str(uuid4())
    response = await client.post(f"/v1/conversations/{conversation}/messages", json={"content": "Unit integration question"}, headers={"Idempotency-Key": ask_key})
    assert response.status_code == 201, response.text
    turn = response.json()
    history = (await client.get(f"/v1/conversations/{conversation}/messages")).json()["items"]
    assert [message["role"] for message in history] == ["user", "assistant"]
    citation = turn["assistant_message"]["citations"][0]
    assert citation["document_id"] == doc and citation["page_number"] == 1
    source = await client.get(f"/v1/documents/{doc}/pages/{citation['page_id']}/image")
    assert source.status_code == 200 and source.headers["Cache-Control"] == "no-store"
    called = len(ai.calls)
    replay = await client.post(f"/v1/conversations/{conversation}/messages", json={"content": "Unit integration question"}, headers={"Idempotency-Key": ask_key})
    assert replay.json() == turn and len(ai.calls) == called
    deleted = await client.delete(f"/v1/documents/{doc}")
    assert deleted.status_code == 202 and deleted.json()["status"] == "deleting"
    assert (await client.get(f"/v1/documents/{doc}/content")).status_code == 404
    assert (await client.post(f"/v1/conversations/{conversation}/messages", json={"content": "Cannot use removed scope"}, headers={"Idempotency-Key": str(uuid4())})).status_code == 409
    cleanup = await queue.claim()
    assert cleanup["kind"] == "delete"
    await Worker(queue, ai, storage).process(cleanup)
    assert (await client.get(f"/v1/documents/{doc}")).status_code == 404
    assert (await client.get(f"/v1/conversations/{conversation}")).json()["scope_available"] is False
    assert (await upload(client, key)).status_code == 404
    replay = await client.post(f"/v1/conversations/{conversation}/messages", json={"content": "Unit integration question"}, headers={"Idempotency-Key": ask_key})
    assert replay.status_code == 409 and replay.json()["error"]["code"] == "scope_unavailable"


async def test_actual_sql_expired_lease_fences_old_worker_and_cleanup_is_delayed(system):
    pool, owner, foreign, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    assert accepted.status_code == 202, accepted.text
    doc = accepted.json()["document"]["id"]
    stale = await queue.claim()
    await pool.execute("UPDATE processing_jobs SET lease_expires_at=now()-interval '1 second' WHERE id=$1", stale["id"])
    fresh = await queue.claim()
    assert fresh["id"] == stale["id"] and fresh["attempt"] == 2 and fresh["lease_token"] != stale["lease_token"]
    with pytest.raises(LostLease):
        await queue.heartbeat(stale)
    await client.delete(f"/v1/documents/{doc}")
    row = await pool.fetchrow("SELECT available_at>now()+interval '59 minutes' AS delayed FROM processing_jobs WHERE document_id=$1 AND kind='delete'", UUID(doc))
    assert row["delayed"]
    with pytest.raises(LostLease):
        await queue.heartbeat(fresh)
    assert await queue.claim() is None


async def test_actual_sql_bounded_retries_and_explicit_retry_new_job(system):
    pool, owner, foreign, repo, storage, ai, queue, client = system
    response = await upload(client)
    assert response.status_code == 202
    doc = UUID(response.json()["document"]["id"])
    for attempt in range(1, 4):
        job = await queue.claim()
        assert job["attempt"] == attempt
        await queue.fail(job, "TEST_PROCESSING_FAILED")
        if attempt < 3:
            assert await queue.claim() is None  # Backoff really prevents immediate claim.
            await pool.execute("UPDATE processing_jobs SET available_at=now()-interval '1 second' WHERE id=$1", job["id"])
    assert (await client.get(f"/v1/documents/{doc}")).json()["status"] == "failed"
    assert await queue.claim() is None
    retried = await client.post(f"/v1/documents/{doc}/retry")
    assert retried.status_code == 202 and retried.json()["job"]["id"] != str(job["id"])
    assert retried.json()["job"]["attempt"] == 0
