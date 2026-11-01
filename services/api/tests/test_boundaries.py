import copy
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4, uuid5

import httpx
import pytest

from pixelrag_api.errors import APIError
from pixelrag_api.gateways import AI, Storage, scoped_key
from pixelrag_api.repository import Repository, cursor_decode, cursor_encode, digest
from pixelrag_api.worker import LostLease, Queue, Worker, valid_manifest


def test_cursor_owner_query_binding_and_stable_digest():
    owner = uuid4()
    row = {"created_at": datetime.now(timezone.utc), "id": uuid4()}
    value = cursor_encode(owner, "messages:test", row)
    assert cursor_decode(value, owner, "messages:test") == tuple(row.values())
    for other, query in [(uuid4(), "messages:test"), (owner, "documents")]:
        with pytest.raises(APIError):
            cursor_decode(value, other, query)
    assert digest({"a": 1, "b": 2}) == digest({"b": 2, "a": 1})


async def test_private_ai_never_follows_redirects_even_with_redirecting_injected_client(settings):
    seen = []
    def transport(request):
        seen.append(request)
        return httpx.Response(307, headers={"Location": "http://ai:8001/unintended"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=True) as client:
        with pytest.raises(APIError) as error:
            await AI(settings, client).call("/internal/v1/retrieve", {"query": "fixture-only"})
    assert error.value.code == "ai_unavailable"
    assert len(seen) == 1
    assert seen[0].url.path == "/internal/v1/retrieve"


@pytest.mark.parametrize("base,expected", [
    ("http://ai:8001", "http://ai:8001/internal/v1/retrieve"),
    ("https://private-gpu.invalid/gateway/pixelrag/", "https://private-gpu.invalid/gateway/pixelrag/internal/v1/retrieve"),
])
async def test_private_ai_sends_only_service_bearer_to_configured_internal_path(settings, base, expected):
    settings.ai_service_url = base
    seen = []
    def transport(request):
        seen.append(request)
        return httpx.Response(200, json={"hits": []})
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        assert await AI(settings, client).call("/internal/v1/retrieve", {"owner_id": "fixture-owner"}) == {"hits": []}
    assert seen[0].url == httpx.URL(expected)
    assert seen[0].headers["authorization"] == "Bearer " + settings.ai_service_token.get_secret_value()
    assert settings.supabase_service_role_key.get_secret_value() not in seen[0].headers.values()


@pytest.mark.parametrize(
    "key",
    [
        "owner/document/../evil",
        "owner/document/%2e%2e",
        "other/document/file",
        "owner/document/a\\b",
        "owner/document//file",
    ],
)
def test_private_paths_reject_traversal_and_wrong_tenant(key):
    with pytest.raises(APIError):
        scoped_key(key, "owner", "document")


async def test_signed_url_ttl_and_checksum_verification(settings):
    seen = []

    def response(request):
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(
                200, json={"signedURL": "/object/sign/documents/test?token=test-only"}
            )
        return httpx.Response(200, content=b"actual-object")

    import hashlib

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        storage = Storage(settings, client)
        signed = await storage.sign(
            "documents", "owner/document/original.pdf", "application/pdf"
        )
        assert (
            0
            < (signed["expires_at"] - datetime.now(timezone.utc)).total_seconds()
            <= 300
        )
        assert b'"expiresIn":300' in seen[0].content
        await storage.verify_object(
            "page-images",
            "owner/doc/page.png",
            hashlib.sha256(b"actual-object").hexdigest(),
            100,
        )
        with pytest.raises(ValueError):
            await storage.verify_object(
                "page-images", "owner/doc/page.png", "0" * 64, 100
            )


@pytest.mark.parametrize("modern", [True, False])
async def test_storage_server_key_headers_support_opaque_and_legacy_keys(settings, modern):
    key = "sb_secret_test-only" if modern else "legacy-test-only-server-jwt"
    from pydantic import SecretStr

    settings.supabase_service_role_key = SecretStr(key)
    seen = []

    def transport(request):
        seen.append(request)
        return httpx.Response(200, json={"signedURL": "/object/sign/documents/test"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        await Storage(settings, client).sign("documents", "owner/doc/original.pdf", "application/pdf")
    assert seen[0].headers["apikey"] == key
    if modern:
        assert "authorization" not in seen[0].headers
    else:
        assert seen[0].headers["authorization"] == "Bearer " + key


def manifest_fixture():
    owner, doc, version = uuid4(), uuid4(), uuid4()
    page = {
        "id": str(uuid5(doc, "page:1")),
        "document_id": str(doc),
        "page_number": 1,
        "width": 100,
        "height": 100,
        "image": {
            "bucket": "page-images",
            "key": f"{owner}/{doc}/{uuid5(doc, 'page:1')}.png",
        },
        "image_sha256": "a" * 64,
    }
    index = {
        "document_id": str(doc),
        "index_version": str(version),
        "pipeline_fingerprint": "test-only-profile",
    }
    manifest = {
        "owner_id": str(owner),
        "schema_version": 1,
        "source_sha256": "b" * 64,
        "index": index,
        "pages": [page],
        "vectors": {
            "count": 1,
            "dimension": 2048,
            "sha256": "c" * 64,
            "key": f"{owner}/{doc}/{version}/index.faiss",
        },
    }
    result = {
        "index": index,
        "pages": [{k: v for k, v in page.items() if k != "image_sha256"}],
    }
    job = {
        "owner_id": owner,
        "document_id": doc,
        "index_version": version,
        "sha256": "b" * 64,
    }
    return result, manifest, job


def test_manifest_rejects_source_page_and_vector_mismatches():
    result, manifest, job = manifest_fixture()
    assert len(valid_manifest(result, manifest, job)) == 1
    for field, value in [("source_sha256", "x" * 64), ("owner_id", str(uuid4()))]:
        changed = copy.deepcopy(manifest)
        changed[field] = value
        with pytest.raises(ValueError):
            valid_manifest(result, changed, job)
    changed = copy.deepcopy(manifest)
    changed["pages"][0]["id"] = str(uuid4())
    with pytest.raises(ValueError):
        valid_manifest(result, changed, job)
    changed = copy.deepcopy(manifest)
    changed["vectors"]["key"] = "other/doc/index.faiss"
    with pytest.raises(ValueError):
        valid_manifest(result, changed, job)


@pytest.mark.parametrize("count", [0, 2, True, 1.0])
def test_whole_page_manifest_requires_exact_integer_vector_coverage(count):
    result, manifest, job = manifest_fixture()
    manifest["vectors"]["count"] = count
    with pytest.raises(ValueError, match="vector metadata"):
        valid_manifest(result, manifest, job)


async def test_worker_never_publishes_unmapped_vector_rows(settings):
    result, manifest, job = manifest_fixture()
    job.update(id=uuid4(), kind="ingest", storage_path=f"{job['owner_id']}/{job['document_id']}/original.pdf")
    result["manifest"] = {"bucket": "retrieval-artifacts", "key":
        f"{job['owner_id']}/{job['document_id']}/{job['index_version']}/manifest.json"}
    manifest["vectors"]["count"] = 2  # One mapped page cannot cover two index rows.
    queue = MagicMock(settings=settings)
    queue.heartbeat = AsyncMock()
    queue.fail = AsyncMock()
    queue.stage = AsyncMock()
    queue.publish = AsyncMock()
    ai, storage = MagicMock(), MagicMock()
    ai.call = AsyncMock(return_value=result)
    storage.read_json = AsyncMock(return_value=manifest)
    storage.verify_object = AsyncMock()
    await Worker(queue, ai, storage).process(job)
    queue.fail.assert_awaited_once_with(job, "PROCESSING_FAILED")
    queue.stage.assert_not_awaited()
    storage.verify_object.assert_not_awaited()
    queue.publish.assert_not_awaited()


async def test_unknown_citations_are_rejected_before_any_database_write():
    repo = Repository(AsyncMock())
    with pytest.raises(ValueError):
        await repo.complete_turn(
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            {
                "content": "Unsupported",
                "citation_ids": [str(uuid4())],
                "answer_status": "grounded",
                "model": "mock",
            },
            [],
        )
    repo.pool.acquire.assert_not_called()


async def test_retrieval_cannot_cross_owner_document_or_index():
    repo = Repository(AsyncMock())
    hit = {
        "id": str(uuid4()),
        "document_id": str(uuid4()),
        "page_id": str(uuid4()),
        "index_version": str(uuid4()),
    }
    with pytest.raises(ValueError):
        await repo.validate_hits(
            uuid4(), [{"document_id": uuid4(), "index_version": uuid4()}], [hit], 5
        )
    repo.pool.fetchrow.assert_not_called()


async def test_stale_lease_or_tombstone_cannot_publish(settings):
    queue = Queue(AsyncMock(), settings)
    conn = AsyncMock()
    job = {
        "owner_id": uuid4(),
        "document_id": uuid4(),
        "id": uuid4(),
        "lease_token": uuid4(),
        "attempt": 1,
        "kind": "ingest",
    }
    conn.fetchrow.side_effect = [{"status": "deleting"}, {"id": job["id"]}]
    with pytest.raises(LostLease):
        await queue.fence(conn, job)
    conn.execute.assert_not_called()
    conn.fetchrow.side_effect = [{"status": "processing"}, None]
    with pytest.raises(LostLease):
        await queue.fence(conn, job)


async def test_unavailable_scope_is_terminal_and_distinct_from_inflight_conflict():
    repo = Repository(AsyncMock())
    conn = AsyncMock()
    conn.fetchrow.return_value = {"scope_invalidated_at": None}
    conn.fetch.return_value = []
    with pytest.raises(APIError) as error:
        await repo.locked_scope(conn, uuid4(), uuid4())
    assert error.value.status == 409
    assert error.value.code == "scope_unavailable"
    from pixelrag_api.errors import conflict

    assert conflict("A turn is already in progress.").code == "conflict"


async def test_deleted_source_cached_replay_uses_terminal_scope_code(settings):
    import json

    conn = MagicMock()
    conn.execute = AsyncMock()
    pool = MagicMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    conn.transaction.return_value.__aenter__ = AsyncMock()
    conn.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    queue = Queue(pool, settings)
    queue.fence = AsyncMock()
    await queue.delete({"owner_id": uuid4(), "document_id": uuid4()})
    cached = conn.execute.await_args_list[1].args
    assert "response_status=409" in cached[0]
    assert json.loads(cached[3])["error"]["code"] == "scope_unavailable"
