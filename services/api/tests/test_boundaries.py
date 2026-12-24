import copy
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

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
                200, json={"signedURL": "/object/sign/documents/owner/document/original.pdf?token=test-only"}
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
        assert signed["url"] == str(seen[0].url) + "?token=test-only"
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
        return httpx.Response(200, json={"signedUrl": "/object/sign/documents/owner/doc/original.pdf?token=test-only"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        await Storage(settings, client).sign("documents", "owner/doc/original.pdf", "application/pdf")
    assert seen[0].headers["apikey"] == key
    if modern:
        assert "authorization" not in seen[0].headers
    else:
        assert seen[0].headers["authorization"] == "Bearer " + key


@pytest.mark.parametrize("reply", [
    {"signedURL": "/object/sign/page-images/foreign/doc/page.png?token=fixture"},
    {"signedURL": "/object/sign/documents/owner/doc/original.pdf?token=fixture"},
    {"signedURL": "/object/sign/page-images/owner/doc/other.png?token=fixture"},
    {"signedURL": "https://example.invalid/object/sign/page-images/owner/doc/page.png?token=fixture"},
    {"signedURL": "/object/sign/page-images/owner/doc/page.png?token="},
    {"signedURL": "/object/sign/page-images/owner/doc/page.png?token=fixture&token=other"},
    {"signedURL": "/object/sign/page-images/owner/doc/page.png?token=fixture#fragment"},
    {"signedURL": "/object/sign/page-images/owner/doc/page.png?token=fixture", "signedUrl": "/different"},
])
async def test_storage_rejects_signing_responses_for_unrequested_assets(settings, reply):
    def response(request):
        assert request.url.path.endswith("/object/sign/page-images/owner/doc/page.png")
        return httpx.Response(200, json=reply)

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        with pytest.raises(ValueError, match="Unexpected signed URL"):
            await Storage(settings, client).sign("page-images", "owner/doc/page.png", "image/png")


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


def citation_boundary_fixture():
    """Synthetic identifiers only; neither PDF content nor an actual inference report."""
    owner, document, version = uuid4(), uuid4(), uuid4()
    page = uuid5(document, "page:7")
    live_citation = uuid5(version, "live-query-source:7")
    experimental_citation = uuid5(
        NAMESPACE_URL, f"pixelrag:colab-evaluation:{'f' * 64}:page:7"
    )
    hit = {
        "id": str(live_citation),
        "document_id": str(document),
        "page_id": str(page),
        "index_version": str(version),
        "rank": 1,
        "page_number": 7,
        "image": {"bucket": "page-images", "key": f"{owner}/{document}/{page}.png"},
        "score": 0.4,
    }
    return owner, document, version, experimental_citation, hit


async def test_experimental_uuid5_answer_cannot_replay_as_live_application_citation():
    owner, _, _, experimental, hit = citation_boundary_fixture()
    assert experimental.version == UUID(hit["id"]).version == 5
    repo = Repository(AsyncMock())
    with pytest.raises(ValueError, match="Invalid answer citations"):
        await repo.complete_turn(
            owner, uuid4(), uuid4(), uuid4(), uuid4(),
            {"content": "Synthetic replay fixture, not a model answer.",
             "citation_ids": [str(experimental)], "answer_status": "grounded", "model": "fixture"},
            [hit],
        )
    repo.pool.acquire.assert_not_called()
    repo.pool.execute.assert_not_called()


async def test_authorized_live_uuid5_citation_remains_accepted():
    owner, _, _, _, hit = citation_boundary_fixture()
    connection, pool = MagicMock(), MagicMock()
    connection.fetchval = AsyncMock(return_value=uuid4())
    connection.execute = AsyncMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    repo = Repository(pool)
    repo.locked_scope = AsyncMock()
    repo.message = AsyncMock(return_value={"synthetic": True})
    repo.finish = AsyncMock()
    conversation, user, assistant, key = uuid4(), uuid4(), uuid4(), uuid4()
    await repo.complete_turn(
        owner, conversation, user, assistant, key,
        {"content": "Synthetic live-source fixture, not a model answer.",
         "citation_ids": [hit["id"]], "answer_status": "grounded", "model": "fixture"},
        [hit],
    )
    repo.locked_scope.assert_awaited_once_with(connection, owner, conversation)
    inserted = connection.execute.await_args.args
    assert "insert into public.citations" in inserted[0]
    assert inserted[1:7] == (
        UUID(hit["id"]), assistant, conversation, owner,
        UUID(hit["document_id"]), UUID(hit["page_id"]),
    )


async def test_experimental_page_uuid_requires_an_actual_owned_database_page():
    owner, document, version, experimental, hit = citation_boundary_fixture()
    hit["page_id"] = str(experimental)
    hit["image"]["key"] = f"{owner}/{document}/{experimental}.png"
    pool = AsyncMock()
    pool.fetchrow.return_value = None
    repo = Repository(pool)
    with pytest.raises(ValueError, match="Source page mismatch"):
        await repo.validate_hits(
            owner, [{"document_id": document, "index_version": version}], [hit], 5
        )
    query = pool.fetchrow.await_args.args
    assert "owner_id=$1 and document_id=$2 and id=$3" in query[0]
    assert query[1:] == (owner, document, experimental)
    pool.execute.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("rank", True), ("rank", 1.0), ("rank", 2),
    ("page_number", True), ("page_number", 1.0),
    ("score", True), ("score", float("nan")), ("score", float("inf")),
])
async def test_malformed_retrieval_metadata_is_rejected_before_page_lookup(field, value):
    owner, document, version, _, hit = citation_boundary_fixture()
    hit[field] = value
    pool = AsyncMock()
    with pytest.raises(ValueError, match="Invalid retrieval metadata"):
        await Repository(pool).validate_hits(
            owner, [{"document_id": document, "index_version": version}], [hit], 1,
        )
    pool.fetchrow.assert_not_awaited()


@pytest.mark.parametrize("owned_document", [False, True])
async def test_experimental_page_uuid_cannot_mint_a_signed_source(owned_document):
    owner, document, _, experimental, _ = citation_boundary_fixture()
    connection, pool, storage = MagicMock(), MagicMock(), AsyncMock()
    connection.fetchrow = AsyncMock(side_effect=[
        {"status": "ready", "storage_path": f"{owner}/{document}/original.pdf"}
        if owned_document else None,
        None,
    ])
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    repo = Repository(pool)
    with pytest.raises(APIError) as error:
        await repo.sign_asset(owner, document, experimental, storage)
    assert error.value.status == 404
    storage.sign.assert_not_awaited()
    first_query = connection.fetchrow.await_args_list[0].args
    assert "owner_id=$1 and id=$2" in first_query[0]
    assert first_query[1:] == (owner, document)
    if owned_document:
        page_query = connection.fetchrow.await_args_list[1].args
        assert "owner_id=$1 and document_id=$2 and id=$3" in page_query[0]
        assert page_query[1:] == (owner, document, experimental)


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
