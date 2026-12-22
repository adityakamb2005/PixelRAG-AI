"""Real asyncpg/SQL workflow; auth, storage and AI below are TEST DOUBLES.

PGlite serializes one connection: these tests cannot prove cross-connection races.
No mock embedding/provider output is real retrieval or AVL milestone evidence.
"""
import hashlib
from contextlib import asynccontextmanager
import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4, uuid5

import asyncpg
import httpx
import pytest
from pydantic import SecretStr

from ai_runtime_fixture import FIXTURE_AI_TOKEN, FixtureObjects
from pixelrag_api.config import Settings
from pixelrag_api.errors import APIError
from pixelrag_api.gateways import AI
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


@pytest.fixture(scope="module")
async def runtime_pool():
    url = os.environ["PIXELRAG_RUNTIME_DATABASE_URL"]
    pool = await asyncpg.create_pool(url, min_size=1, max_size=1, ssl=False, timeout=10, command_timeout=10)
    try:
        yield pool
    finally:
        # PGlite's wire bridge does not complete asyncpg's Terminate handshake.
        pool.terminate()


@pytest.fixture
async def system(runtime_pool):
    url = os.environ["PIXELRAG_RUNTIME_DATABASE_URL"]
    pool = runtime_pool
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
    try:
        async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Authorization": f"Bearer {owner}"}) as client:
            yield pool, owner, foreign, repo, storage, ai, queue, client
    finally:
        for table in ("documents", "conversations", "idempotency_requests"):
            await pool.execute(f"DELETE FROM public.{table} WHERE owner_id=ANY($1::uuid[])", [owner, foreign])
        await pool.execute("DELETE FROM auth.users WHERE id=ANY($1::uuid[])", [owner, foreign])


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


@asynccontextmanager
async def private_ai_process(directory):
    entrypoint = Path(__file__).with_name("ai_runtime_fixture.py")
    scripts = Path("Scripts/python.exe" if os.name == "nt" else "bin/python")
    executable = entrypoint.parents[2] / "services/ai/.venv" / scripts
    port_file = directory / "port"
    port_file.unlink(missing_ok=True)
    with (directory / "ai-fixture.log").open("wb") as logs, subprocess.Popen(
        [str(executable), str(entrypoint), str(directory)], stdout=logs, stderr=subprocess.STDOUT,
    ) as process:
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=1) as http:
                async with asyncio.timeout(20):
                    while process.poll() is None:
                        if port_file.is_file():
                            port = port_file.read_text(encoding="ascii")
                            if port.isdecimal():
                                base = f"http://127.0.0.1:{port}"
                                try:
                                    if (await http.get(base + "/healthz")).status_code == 200:
                                        break
                                except httpx.TransportError:
                                    pass
                        await asyncio.sleep(0.05)
                    else:
                        pytest.fail("The private AI fixture exited during startup.")
                yield base
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()


@pytest.mark.skipif(os.environ.get("PIXELRAG_RUNTIME_REAL_AI") != "1", reason="Requires both locked Python virtualenvs.")
async def test_actual_sql_and_private_ai_render_publish_restart_and_cite(system, tmp_path, monkeypatch):
    _, _, foreign, _, storage, app_ai, queue, client = system
    storage.objects = FixtureObjects(tmp_path / "objects")
    async with httpx.AsyncClient(trust_env=False) as transport:
        def gateway(base):
            return AI(queue.settings.model_copy(update={
                "ai_service_url": base, "ai_service_token": SecretStr(FIXTURE_AI_TOKEN),
            }), transport)

        async with private_ai_process(tmp_path) as base:
            rejected = await transport.post(base + "/internal/v1/retrieve", json={})
            assert rejected.status_code == 401
            original = (tmp_path / "input.pdf").read_bytes()
            accepted = await client.post("/v1/documents",
                files={"file": ("fixture.pdf", original, "application/pdf")},
                headers={"Idempotency-Key": str(uuid4())})
            assert accepted.status_code == 202, accepted.text
            doc = accepted.json()["document"]["id"]
            await Worker(queue, gateway(base), storage).process(await queue.claim())
            ready = await client.get(f"/v1/documents/{doc}")
            assert ready.json()["status"] == "ready", ready.text
            pages = (await client.get(f"/v1/documents/{doc}/pages")).json()["items"]
            assert [row["page_number"] for row in pages] == [1, 2]
            assert not list((tmp_path / "scratch").iterdir())

        # A replacement process must load the committed index and page images.
        async with private_ai_process(tmp_path) as base:
            real_ai = gateway(base)
            monkeypatch.setattr(app_ai, "call", real_ai.call)
            created = await client.post("/v1/conversations", json={"document_ids": [doc]})
            assert created.status_code == 201
            conversation = created.json()["id"]
            messages = f"/v1/conversations/{conversation}/messages"
            answered = await client.post(messages, json={"content": "Fixture question", "top_k": 1},
                                         headers={"Idempotency-Key": str(uuid4())})
            assert answered.status_code == 201, answered.text
            assistant = answered.json()["assistant_message"]
            citation, = assistant["citations"]
            assert citation["page_number"] == 2 and citation["page_id"] == pages[1]["id"]
            assert citation["document_id"] == doc
            assert (await client.get(messages)).json()["items"][-1] == assistant
            for path in (f"/v1/documents/{doc}/content", f"/v1/documents/{doc}/pages/{citation['page_id']}/image"):
                signed = await client.get(path)
                assert signed.status_code == 200 and signed.headers["Cache-Control"] == "no-store"
                assert (await client.get(path, headers={"Authorization": f"Bearer {foreign}"})).status_code == 404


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


async def test_actual_sql_failed_cleanup_can_retry_without_duplicate_or_replaced_lease(system):
    """Real queue/repository SQL; object storage remains the explicit fixture."""
    pool, owner, foreign, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    doc = UUID(accepted.json()["document"]["id"])
    assert (await client.delete(f"/v1/documents/{doc}")).status_code == 202
    for attempt in range(1, 4):
        job = await queue.claim()
        assert job["kind"] == "delete" and job["attempt"] == attempt
        await queue.fail(job, "TEST_CLEANUP_UNAVAILABLE")
        if attempt < 3:
            assert await queue.claim() is None
            await pool.execute("UPDATE processing_jobs SET available_at=now()-interval '1 second' WHERE id=$1", job["id"])
    failed = (await client.get(f"/v1/documents/{doc}")).json()
    assert failed["status"] == "deleting" and failed["error_code"] == "TEST_CLEANUP_UNAVAILABLE"
    assert await queue.claim() is None and storage.objects
    assert (await client.get(f"/v1/documents/{doc}/content")).status_code == 404
    assert (await client.delete(f"/v1/documents/{doc}", headers={"Authorization": f"Bearer {foreign}"})).status_code == 404

    retry = await client.delete(f"/v1/documents/{doc}")
    assert retry.status_code == 202 and retry.json()["error_code"] is None
    pending = await pool.fetchrow("SELECT * FROM processing_jobs WHERE owner_id=$1 AND document_id=$2 AND kind='delete' AND status='queued'", owner, doc)
    assert pending["id"] != job["id"] and pending["attempt"] == 0 and pending["max_attempts"] == 3
    assert (await client.delete(f"/v1/documents/{doc}")).status_code == 202
    assert await pool.fetchval("SELECT count(*) FROM processing_jobs WHERE owner_id=$1 AND document_id=$2 AND kind='delete' AND status='queued'", owner, doc) == 1
    repeated = await pool.fetchrow("SELECT * FROM processing_jobs WHERE id=$1", pending["id"])
    assert repeated["available_at"] == pending["available_at"]

    claimed = await queue.claim()
    assert claimed["id"] == pending["id"] and claimed["attempt"] == 1
    assert (await client.delete(f"/v1/documents/{doc}")).status_code == 202
    live = await pool.fetchrow("SELECT * FROM processing_jobs WHERE id=$1", claimed["id"])
    assert live["lease_token"] == claimed["lease_token"] and live["attempt"] == 1 and live["status"] == "indexing"
    await Worker(queue, ai, storage).process(claimed)
    assert not storage.objects and ai.calls == []
    assert (await client.get(f"/v1/documents/{doc}")).status_code == 404


async def test_actual_sql_partial_artifacts_stay_unpublished_and_are_purged_on_delete(system):
    """Artifact bytes below are named fixtures, not images, embeddings or real FAISS."""
    pool, owner, foreign, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    doc = UUID(accepted.json()["document"]["id"])
    job = await queue.claim()

    class PartialFixtureBuild:
        async def call(self, route, payload, timeout=90):
            result = await ai.call(route, payload, timeout)
            vector_key = f"{owner}/{doc}/{payload['index_version']}/index.faiss"
            del storage.objects[("retrieval-artifacts", vector_key)]
            return result

    await Worker(queue, PartialFixtureBuild(), storage).process(job)
    row = await pool.fetchrow("SELECT * FROM documents WHERE owner_id=$1 AND id=$2", owner, doc)
    assert row["status"] == "queued" and row["error_code"] == "PROCESSING_FAILED"
    assert row["index_version"] is None and row["page_count"] is None and row["pipeline_fingerprint"] is None
    assert await pool.fetchval("SELECT count(*) FROM document_pages WHERE owner_id=$1 AND document_id=$2", owner, doc) == 0
    assert any(bucket == "page-images" for bucket, key in storage.objects)
    assert any(bucket == "retrieval-artifacts" for bucket, key in storage.objects)
    assert (await client.get(f"/v1/documents/{doc}/content")).status_code == 409
    assert (await client.get(f"/v1/documents/{doc}/pages")).status_code == 409
    assert (await client.post("/v1/conversations", json={"document_ids": [str(doc)]})).status_code == 409

    assert (await client.delete(f"/v1/documents/{doc}")).status_code == 202
    # The fixture build has already returned and cannot write late artifacts. Only
    # this isolated test database advances the conservative production grace period.
    await pool.execute("UPDATE processing_jobs SET available_at=now()-interval '1 second' WHERE document_id=$1 AND kind='delete'", doc)
    cleanup = await queue.claim()
    assert cleanup["kind"] == "delete"
    await Worker(queue, ai, storage).process(cleanup)
    assert not storage.objects and len(ai.calls) == 1
    assert (await client.get(f"/v1/documents/{doc}")).status_code == 404


async def test_actual_sql_upload_reservation_fences_late_publication_after_reconciliation(system):
    """Simulated delayed request; recovery and rejection execute actual repository SQL."""
    pool, owner, foreign, repo, storage, ai, queue, client = system
    document, key = uuid4(), uuid4()
    body = b"%PDF-mock-upload-reservation-only"
    request_hash = digest({"synthetic": "stale-upload"})
    object_key = f"{owner}/{document}/original.pdf"
    storage.objects[("documents", object_key)] = body
    # INSERT an already-aged crash checkpoint; production touch triggers remain enabled.
    await pool.execute("""INSERT INTO idempotency_requests
        (owner_id,operation,key,request_sha256,resource_ids,created_at,updated_at)
        VALUES($1,'upload_document',$2,$3,$4::jsonb,now()-interval '11 minutes',now()-interval '11 minutes')""",
        owner, key, request_hash, json.dumps({"document_id": str(document)}))
    await queue.reconcile_uploads(storage)
    assert not storage.objects
    reservation = await pool.fetchrow("SELECT * FROM idempotency_requests WHERE owner_id=$1 AND key=$2", owner, key)
    assert reservation["status"] == "failed" and reservation["response_status"] == 502
    with pytest.raises(APIError) as error:
        await repo.create_document(owner, document, "Synthetic delayed upload", "fixture.pdf",
                                   len(body), hashlib.sha256(body).hexdigest(), key, 1073741824)
    assert error.value.code == "storage_unavailable" and error.value.status == 502
    assert await pool.fetchval("SELECT count(*) FROM documents WHERE owner_id=$1 AND id=$2", owner, document) == 0
    assert await pool.fetchval("SELECT count(*) FROM processing_jobs WHERE owner_id=$1 AND document_id=$2", owner, document) == 0
    with pytest.raises(APIError) as replay:
        await repo.reserve(owner, "upload_document", key, request_hash, {"document_id": str(document)})
    assert replay.value.status == 502


async def test_actual_sql_failed_upload_purge_retains_replay_and_allows_other_cleanup(system):
    pool, owner, other, repo, storage, ai, queue, client = system
    blocked, removable, key, other_key = (uuid4() for _ in range(4))
    failure = APIError(413, "quota_exceeded", "Document storage quota exceeded.")
    stamp = datetime.now(timezone.utc) - timedelta(minutes=20)
    await pool.execute("""INSERT INTO idempotency_requests
        (owner_id,operation,key,request_sha256,resource_ids,created_at,updated_at,status,response_status,response_body)
        VALUES($1,'upload_document',$2,$3,$4::jsonb,$5,$5,'failed',413,$6::jsonb),
              ($7,'upload_document',$8,$3,$9::jsonb,$5,$5::timestamptz+interval '1 second','in_progress',null,null)""",
        owner, key, 'a' * 64, json.dumps({'document_id': str(blocked)}), stamp,
        json.dumps(failure.body()), other, other_key, json.dumps({'document_id': str(removable)}))
    for identity, document in ((owner, blocked), (other, removable)):
        storage.objects['documents', f'{identity}/{document}/original.pdf'] = b'%PDF-fixture'
    attempted = []
    purge = storage.purge

    async def partially_available(identity, document):
        attempted.append((identity, document))
        if identity == str(owner):
            raise OSError('synthetic storage outage')
        await purge(identity, document)

    storage.purge = partially_available
    with pytest.raises(RuntimeError, match='Upload cleanup incomplete'):
        await queue.reconcile_uploads(storage)
    # Only this candidate retains its resource reservation; the other owner's
    # independently committed cleanup must survive a neighboring Storage error.
    assert attempted == [(str(owner), str(blocked)), (str(other), str(removable))]
    assert set(storage.objects) == {('documents', f'{owner}/{blocked}/original.pdf')}
    retained = await pool.fetchval('SELECT resource_ids FROM idempotency_requests WHERE owner_id=$1 AND key=$2', owner, key)
    assert json.loads(retained) == {'document_id': str(blocked)}
    for identity, replay_key, expected in ((owner, key, 413), (other, other_key, 502)):
        with pytest.raises(APIError) as replay:
            await repo.reserve(identity, 'upload_document', replay_key, 'a' * 64, {})
        assert replay.value.status == expected
    await queue.reconcile_uploads(storage)
    assert len(attempted) == 2  # Failed cleanup respects the age threshold before retry.


async def test_actual_sql_reconciliation_keeps_committed_source_and_failure_response(system):
    pool, owner, other, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    identity = accepted.json()['document']['id']
    key = uuid4()
    failure = APIError(409, 'conflict', 'The request conflicts with the current state.')
    await pool.execute("""INSERT INTO idempotency_requests
        (owner_id,operation,key,request_sha256,resource_ids,created_at,updated_at,status,response_status,response_body)
        VALUES($1,'upload_document',$2,$3,$4::jsonb,now()-interval '20 minutes',now()-interval '20 minutes',
               'failed',409,$5::jsonb)""", owner, key, 'a' * 64, json.dumps({'document_id': identity}),
        json.dumps(failure.body()))
    objects = dict(storage.objects)
    await queue.reconcile_uploads(storage)
    assert objects and storage.objects == objects
    assert json.loads(await pool.fetchval('SELECT resource_ids FROM idempotency_requests WHERE owner_id=$1 AND key=$2',
                                          owner, key)) == {}
    with pytest.raises(APIError) as replay:
        await repo.reserve(owner, 'upload_document', key, 'a' * 64, {})
    assert replay.value.body()['error']['code'] == 'conflict'
    assert replay.value.status == 409


async def test_actual_sql_crash_recovery_fails_stale_turns_without_failing_fresh_requests(system):
    """Seed crash checkpoints with aged INSERTs; do not change production clock/triggers."""
    pool, owner, foreign, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    doc = accepted.json()["document"]["id"]
    await Worker(queue, ai, storage).process(await queue.claim())
    checkpoints = []
    question = Question(content="Synthetic interrupted request checkpoint")
    for stale in (True, False):
        conversation = UUID((await client.post("/v1/conversations", json={"document_ids": [doc]})).json()["id"])
        user, assistant, key = uuid4(), uuid4(), uuid4()
        stamp = datetime.now(timezone.utc) - timedelta(minutes=6 if stale else 0)
        await pool.execute("""INSERT INTO messages
            (id,owner_id,conversation_id,role,status,content,created_at,updated_at)
            VALUES($1,$2,$3,'user','completed',$4,$5,$5),($6,$2,$3,'assistant','pending','',$5,$5)""",
            user, owner, conversation, question.content, stamp, assistant)
        await pool.execute("""INSERT INTO idempotency_requests
            (owner_id,operation,key,request_sha256,resource_ids,created_at,updated_at)
            VALUES($1,'create_message',$2,$3,$4::jsonb,$5,$5)""",
            owner, key, digest({"conversation_id": conversation, **question.model_dump()}),
            json.dumps({"user_id": str(user), "assistant_id": str(assistant), "conversation_id": str(conversation)}), stamp)
        checkpoints.append((stale, conversation, assistant, key))
    await queue.recover_messages()
    for stale, conversation, assistant, key in checkpoints:
        message = await pool.fetchrow("SELECT * FROM messages WHERE owner_id=$1 AND id=$2", owner, assistant)
        reservation = await pool.fetchrow("SELECT * FROM idempotency_requests WHERE owner_id=$1 AND key=$2", owner, key)
        assert message["status"] == ("failed" if stale else "pending")
        assert message["error_code"] == ("API_RESTART" if stale else None)
        assert message["content"] == ""
        assert reservation["status"] == ("failed" if stale else "in_progress")
        replay = await client.post(f"/v1/conversations/{conversation}/messages", json=question.model_dump(),
                                   headers={"Idempotency-Key": str(key)})
        assert replay.status_code == (502 if stale else 409)
        assert await pool.fetchval("SELECT count(*) FROM citations WHERE owner_id=$1 AND message_id=$2", owner, assistant) == 0
    assert ai.calls == ["/internal/v1/indexes/build"]


async def test_actual_sql_late_turn_cannot_start_publish_or_finish_a_reused_key(system):
    pool, owner, _, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    document = accepted.json()['document']['id']
    await Worker(queue, ai, storage).process(await queue.claim())
    conversation = UUID((await client.post('/v1/conversations', json={'document_ids': [document]})).json()['id'])
    key = uuid4()
    question = Question(content='Synthetic delayed turn')
    old_user, old_assistant, new_user, new_assistant = (uuid4() for _ in range(4))
    old = {'conversation_id': conversation, 'user_id': old_user, 'assistant_id': old_assistant}
    new = {'conversation_id': conversation, 'user_id': new_user, 'assistant_id': new_assistant}
    error = APIError(502, 'ai_unavailable', 'The request was interrupted.', True)
    answer = {'model': 'fixture-only', 'answer_status': 'insufficient_evidence', 'content': 'Fixture abstention.', 'citation_ids': []}
    assert await repo.reserve(owner, 'create_message', key, 'a' * 64, old) is None
    await repo.start_turn(owner, conversation, question, old_user, old_assistant, key)

    # A crash can leave a fresh pending message with an earlier reservation.
    # Capture that legal interleaving without advancing the database clock.
    assert await repo.finish(owner, 'create_message', key, error.body(), error.status, old)
    with pytest.raises(APIError, match='conflict'):
        await repo.complete_turn(owner, conversation, old_user, old_assistant, key, answer, [])
    assert await pool.fetchval('SELECT status FROM messages WHERE id=$1', old_assistant) == 'pending'
    with pytest.raises(APIError, match='conflict') as stopped:
        await repo.start_turn(owner, conversation, question, old_user, old_assistant, key)
    assert 'no longer active' in stopped.value.message

    # Simulate expiry of the terminal replay row in this isolated database.
    await pool.execute('DELETE FROM idempotency_requests WHERE owner_id=$1 AND key=$2', owner, key)
    assert await repo.reserve(owner, 'create_message', key, 'a' * 64, new) is None
    await repo.fail_turn(owner, old_assistant, key, error)
    with pytest.raises(APIError, match='conflict'):
        await repo.start_turn(owner, conversation, question, old_user, old_assistant, key)
    await repo.start_turn(owner, conversation, question, new_user, new_assistant, key)
    await repo.complete_turn(owner, conversation, new_user, new_assistant, key, answer, [])
    replay = await repo.reserve(owner, 'create_message', key, 'a' * 64, new)
    assert replay['assistant_message']['id'] == str(new_assistant)
    assert await pool.fetchval('SELECT count(*) FROM messages WHERE conversation_id=$1', conversation) == 4


async def test_actual_sql_upload_failure_cannot_finish_a_different_document_reservation(system):
    pool, owner, _, repo, storage, ai, queue, client = system
    key, current, expired = uuid4(), uuid4(), uuid4()
    assert await repo.reserve(owner, 'upload_document', key, 'a' * 64, {'document_id': current}) is None
    assert not await repo.finish(owner, 'upload_document', key, {'fixture': True}, 502, {'document_id': expired})
    assert await pool.fetchval('SELECT status FROM idempotency_requests WHERE owner_id=$1 AND key=$2', owner, key) == 'in_progress'


async def test_actual_sql_frozen_session_denies_new_upload_and_late_answer_but_allows_deletion(system):
    pool, owner, other, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    document = accepted.json()['document']['id']
    await Worker(queue, ai, storage).process(await queue.claim())
    conversation = UUID((await client.post('/v1/conversations', json={'document_ids': [document]})).json()['id'])
    user, assistant, key = uuid4(), uuid4(), uuid4()
    await repo.reserve(owner, 'create_message', key, 'a' * 64,
                       {'conversation_id': conversation, 'user_id': user, 'assistant_id': assistant})
    await repo.start_turn(owner, conversation, Question(content='Fixture question'), user, assistant, key)
    await pool.fetchval('select pixelrag_private.freeze_account($1)', owner)

    denied = await upload(client)
    assert denied.status_code == 409 and denied.json()['error']['code'] == 'conflict'
    assert storage.uploads == 1
    answer = {'model': 'fixture-only', 'answer_status': 'insufficient_evidence', 'content': 'Fixture.', 'citation_ids': []}
    with pytest.raises(asyncpg.PostgresError) as denied:
        await repo.complete_turn(owner, conversation, user, assistant, key, answer, [])
    assert denied.value.sqlstate == 'PR001'
    await repo.fail_turn(owner, assistant, key, APIError(409, 'conflict', 'Account writes are unavailable.'))
    assert await pool.fetchval('select status from messages where id=$1', assistant) == 'failed'
    assert (await client.delete(f'/v1/documents/{document}')).status_code == 202
    cleanup = await queue.claim()
    assert cleanup['kind'] == 'delete'
    await Worker(queue, ai, storage).process(cleanup)
    assert not storage.objects


async def test_actual_sql_terminal_idempotency_retention_preserves_active_and_unresolved_requests(system):
    """Actual expiry SQL; age fixtures use INSERTs so production touch triggers stay enabled."""
    pool, owner, foreign, repo, storage, ai, queue, client = system
    now = datetime.now(timezone.utc)
    old, recent, expired, future = now - timedelta(hours=25), now - timedelta(hours=23), now - timedelta(hours=1), now + timedelta(hours=1)
    cases = {}
    async def seed(name, operation="create_message", status="completed", resources=None,
                   updated=old, expires=expired, identity=owner, key=None):
        key = key or uuid4()
        body = {"cached": name} if status == "completed" else APIError(404, "not_found", "Resource not found.").body()
        row = await pool.fetchrow("""INSERT INTO idempotency_requests
            (owner_id,operation,key,request_sha256,status,resource_ids,response_status,response_body,
             created_at,updated_at,expires_at) VALUES($1,$2,$3,$4,$5,$6::jsonb,$7,$8::jsonb,$9,$10,$11)
            RETURNING id""", identity, operation, key, "a" * 64, status, json.dumps(resources or {}),
            None if status == "in_progress" else 200 if status == "completed" else 404,
            None if status == "in_progress" else json.dumps(body), now - timedelta(hours=50), updated, expires)
        cases[name] = (row["id"], key)
        return key
    reusable = await seed("completed_upload", "upload_document", resources={"document_id": str(uuid4())})
    await seed("completed_message")
    await seed("failed_message", status="failed", resources={"assistant_id": str(uuid4())})
    await seed("reconciled_upload", "upload_document", "failed")
    await seed("active_upload", "upload_document", "in_progress", {"document_id": str(uuid4())})
    await seed("active_message", status="in_progress")
    await seed("unresolved_upload", "upload_document", "failed", {"document_id": str(uuid4())})
    await seed("unrecognized_upload_resources", "upload_document", "failed", {"unknown": str(uuid4())})
    await seed("recent_terminal", updated=recent)
    await seed("future_expiry", expires=future)
    await seed("recent_deletion", "upload_document", "failed", updated=recent)
    # Same external key is unrelated in another owner scope; its recent cached
    # response must survive when the expired original owner row is removed.
    await seed("foreign_recent", "upload_document", updated=recent, identity=foreign, key=reusable)
    assert await queue.expire_requests() == 4
    removed = {"completed_upload", "completed_message", "failed_message", "reconciled_upload"}
    for name, (row_id, _) in cases.items():
        assert await pool.fetchval("SELECT EXISTS(SELECT 1 FROM idempotency_requests WHERE id=$1)", row_id) is (name not in removed)
    # Retained replay/digest protection remains stable; only the expired owner's
    # completed key can become a new reservation, with a fresh resource identity.
    assert await repo.reserve(foreign, "upload_document", reusable, "a" * 64, {}) == {"cached": "foreign_recent"}
    with pytest.raises(APIError) as mismatch:
        await repo.reserve(foreign, "upload_document", reusable, "b" * 64, {})
    assert mismatch.value.status == 409
    fresh_resources = {"document_id": str(uuid4())}
    assert await repo.reserve(owner, "upload_document", reusable, "b" * 64, fresh_resources) is None
    renewed = await pool.fetchrow("SELECT * FROM idempotency_requests WHERE owner_id=$1 AND operation='upload_document' AND key=$2", owner, reusable)
    assert renewed["id"] != cases["completed_upload"][0]
    assert renewed["status"] == "in_progress" and json.loads(renewed["resource_ids"]) == fresh_resources
    assert await queue.expire_requests() == 0
    assert not storage.objects and ai.calls == []
    assert await pool.fetchval("SELECT count(*) FROM documents WHERE owner_id=ANY($1::uuid[])", [owner, foreign]) == 0


async def test_actual_sql_idempotency_expiry_is_bounded_and_does_not_remove_active_work(system):
    pool, owner, foreign, repo, storage, ai, queue, client = system
    stamp = datetime.now(timezone.utc) - timedelta(hours=25)
    await pool.executemany("""INSERT INTO idempotency_requests
        (owner_id,operation,key,request_sha256,status,response_status,response_body,created_at,updated_at,expires_at)
        VALUES($1,'create_message',$2,$3,'completed',200,'{}'::jsonb,$4,$4,$4)""",
        [(owner if number % 2 == 0 else foreign, uuid4(), "f" * 64, stamp) for number in range(101)])
    await pool.execute("""INSERT INTO idempotency_requests
        (owner_id,operation,key,request_sha256,created_at,updated_at,expires_at)
        VALUES($1,'upload_document',$2,$3,$4,$4,$4)""", owner, uuid4(), "f" * 64, stamp)
    assert await queue.expire_requests() == 100
    assert await pool.fetchval("SELECT count(*) FROM idempotency_requests WHERE owner_id=ANY($1::uuid[])", [owner, foreign]) == 2
    assert await queue.expire_requests() == 1
    assert await queue.expire_requests() == 0
    assert await pool.fetchval("SELECT count(*) FROM idempotency_requests WHERE owner_id=ANY($1::uuid[]) AND status='in_progress'", [owner, foreign]) == 1
    assert not storage.objects and ai.calls == []


@pytest.mark.parametrize("terminal", [False, True])
async def test_actual_sql_recent_requeued_or_failed_ingest_keeps_cleanup_grace(system, terminal):
    """A transport failure does not prove the remote AI build stopped writing."""
    pool, owner, foreign, repo, storage, ai, queue, client = system
    accepted = await upload(client)
    doc = UUID(accepted.json()["document"]["id"])
    if terminal:
        await pool.execute("UPDATE processing_jobs SET max_attempts=1 WHERE owner_id=$1 AND document_id=$2", owner, doc)
    job = await queue.claim()
    await queue.fail(job, "TEST_TRANSPORT_INTERRUPTED")
    assert (await client.get(f"/v1/documents/{doc}")).json()["status"] == ("failed" if terminal else "queued")
    assert (await client.delete(f"/v1/documents/{doc}")).status_code == 202
    cleanup = await pool.fetchrow("SELECT * FROM processing_jobs WHERE owner_id=$1 AND document_id=$2 AND kind='delete'", owner, doc)
    assert cleanup["available_at"] > datetime.now(timezone.utc) + timedelta(minutes=59)
    assert (await client.get(f"/v1/documents/{doc}/content")).status_code == 404
    assert await queue.claim() is None and ai.calls == []
    assert (await client.delete(f"/v1/documents/{doc}")).status_code == 202
    repeated = await pool.fetchrow("SELECT * FROM processing_jobs WHERE id=$1", cleanup["id"])
    assert repeated["available_at"] == cleanup["available_at"]


def private_pdf_input() -> tuple[bytes, str]:
    """Explicit opt-in only; never emit paths, raw parser errors or PDF bytes."""
    filename = os.environ.get("PIXELRAG_RUNTIME_REAL_PDF", "")
    expected = os.environ.get("PIXELRAG_RUNTIME_REAL_PDF_SHA256", "")
    if not filename or re.fullmatch(r"[a-f0-9]{64}", expected) is None:
        pytest.fail("private_pdf_configuration_invalid", pytrace=False)
    source = Path(filename)
    try:
        if source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= 52_428_800:
            pytest.fail("private_pdf_input_unavailable", pytrace=False)
        with source.open("rb") as stream:
            data = stream.read(52_428_801)
    except OSError:
        pytest.fail("private_pdf_input_unavailable", pytrace=False)
    if len(data) > 52_428_800 or not data.startswith(b"%PDF-"):
        pytest.fail("private_pdf_input_invalid", pytrace=False)
    if hashlib.sha256(data).hexdigest() != expected:
        pytest.fail("private_pdf_checksum_mismatch", pytrace=False)
    return data, expected


@pytest.mark.skipif(
    not any(name in os.environ for name in ("PIXELRAG_RUNTIME_REAL_PDF", "PIXELRAG_RUNTIME_REAL_PDF_SHA256")),
    reason="Private PDF runtime probe is opt-in; ordinary SQL tests are not real-PDF or inference evidence.",
)
async def test_real_private_pdf_owned_upload_and_unavailable_ai_retries_without_publication(system):
    """Actual private PDF and repository SQL; Auth/Storage doubles, deliberately NO AI output."""
    pdf, checksum = private_pdf_input()
    pool, owner, foreign, repo, storage, mock_ai, queue, client = system
    key = str(uuid4())
    files = {"file": ("private-runtime-probe.pdf", pdf, "application/pdf")}
    unauthenticated = await client.post("/v1/documents", files=files,
        headers={"Idempotency-Key": key, "Authorization": ""})
    assert unauthenticated.status_code == 401
    assert storage.uploads == 0

    accepted = await client.post("/v1/documents", files=files, headers={"Idempotency-Key": key})
    assert accepted.status_code == 202
    doc = UUID(accepted.json()["document"]["id"])
    row = await pool.fetchrow("SELECT * FROM public.documents WHERE id=$1", doc)
    assert row["owner_id"] == owner and row["sha256"] == checksum and row["byte_size"] == len(pdf)
    assert row["storage_path"] == f"{owner}/{doc}/original.pdf" and row["status"] == "queued"
    assert storage.uploads == 1 and len(storage.objects) == 1
    stored = storage.objects[("documents", row["storage_path"])]
    # Comparing hashes/lengths prevents assertion failures from dumping private PDF bytes.
    assert len(stored) == len(pdf) and hashlib.sha256(stored).hexdigest() == checksum
    for route in (f"/v1/documents/{doc}", f"/v1/documents/{doc}/content",
                  f"/v1/documents/{doc}/jobs/latest", f"/v1/documents/{doc}/pages"):
        assert (await client.get(route, headers={"Authorization": f"Bearer {foreign}"})).status_code == 404
    assert (await client.post(f"/v1/documents/{doc}/retry",
        headers={"Authorization": f"Bearer {foreign}"})).status_code == 404

    job = await queue.claim()
    assert job["owner_id"] == owner and job["document_id"] == doc and job["attempt"] == 1
    assert job["storage_path"] == row["storage_path"] and job["sha256"] == checksum
    assert (await client.get(f"/v1/documents/{doc}")).json()["status"] == "processing"

    class UnavailableAI:
        """A fail-closed transport boundary, not an embedding or answer simulator."""
        def __init__(self):
            self.calls = []

        async def call(self, route, payload, timeout=90):
            self.calls.append((route, payload))
            raise APIError(503, "ai_unavailable", "Real GPU service is unavailable for this CPU probe.", True)

    unavailable = UnavailableAI()
    await Worker(queue, unavailable, storage).process(job)
    assert len(unavailable.calls) == 1 and mock_ai.calls == []
    route, payload = unavailable.calls[0]
    assert route == "/internal/v1/indexes/build"
    assert payload["owner_id"] == owner and payload["document_id"] == doc
    assert payload["source"] == {"bucket": "documents", "key": row["storage_path"]}
    assert payload["sha256"] == checksum
    failed = await pool.fetchrow("SELECT * FROM public.documents WHERE id=$1", doc)
    assert failed["status"] == "queued" and failed["error_code"] == "PROCESSING_FAILED"
    assert failed["index_version"] is None and failed["pipeline_fingerprint"] is None and failed["page_count"] is None
    pending = await pool.fetchrow("SELECT *,available_at>now() AS backed_off FROM public.processing_jobs WHERE id=$1", job["id"])
    assert pending["status"] == "queued" and pending["attempt"] == 1 and pending["backed_off"]
    assert pending["lease_token"] is None and pending["lease_expires_at"] is None
    assert await queue.claim() is None
    assert await pool.fetchval("SELECT count(*) FROM public.document_pages WHERE document_id=$1", doc) == 0
    assert len(storage.objects) == 1 and all(bucket == "documents" for bucket, _ in storage.objects)
    assert (await client.post("/v1/conversations", json={"document_ids": [str(doc)]})).status_code == 409
    assert mock_ai.calls == []  # No retrieval or VLM transport was invoked.

    assert (await client.delete(f"/v1/documents/{doc}")).status_code == 202
    # This deliberately fail-only AI never started a remote build. Advance only the
    # isolated SQL fixture's conservative grace to exercise eventual deletion now.
    await pool.execute("UPDATE processing_jobs SET available_at=now()-interval '1 second' WHERE document_id=$1 AND kind='delete'", doc)
    cleanup = await queue.claim()
    assert cleanup["kind"] == "delete"
    await Worker(queue, unavailable, storage).process(cleanup)
    assert len(unavailable.calls) == 1 and not storage.objects
    assert (await client.get(f"/v1/documents/{doc}")).status_code == 404
