"""Source signing and cleanup integrity; all rows and HTTP objects are fixtures."""
import json
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4, uuid5

import httpx
import pytest

from pixelrag_api.errors import APIError
from pixelrag_api.gateways import Storage
from pixelrag_api.repository import Repository
from test_routes import client_for


@pytest.mark.parametrize("source,corruption", [
    ("original", "foreign_owner"), ("original", "wrong_object"),
    ("page", "foreign_owner"), ("page", "wrong_object"), ("page", "traversal"),
])
async def test_owned_rows_cannot_authorize_a_noncanonical_private_storage_object(source, corruption):
    owner, document = uuid4(), uuid4()
    page = uuid5(document, "page:7")
    expected = f"{owner}/{document}/" + ("original.pdf" if source == "original" else f"{page}.png")
    corrupted = {
        "foreign_owner": expected.replace(str(owner), str(uuid4())),
        "wrong_object": f"{owner}/{document}/unrelated-object.bin",
        "traversal": f"{owner}/{document}/../other-document/secret.png",
    }[corruption]
    doc = {"status": "ready", "storage_path": corrupted if source == "original" else f"{owner}/{document}/original.pdf"}
    row = {"image_path": corrupted}
    connection, pool, storage = MagicMock(), MagicMock(), AsyncMock()
    connection.fetchrow = AsyncMock(side_effect=[doc, row])
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    with pytest.raises(ValueError, match="Source object identity mismatch"):
        await Repository(pool).sign_asset(owner, document, page if source == "page" else None, storage)
    storage.sign.assert_not_awaited()


@pytest.mark.parametrize("page_image", [False, True])
async def test_canonical_owned_source_paths_are_still_signed(page_image):
    owner, document, page = uuid4(), uuid4(), uuid4()
    original = f"{owner}/{document}/original.pdf"
    image = f"{owner}/{document}/{page}.png"
    connection, pool, storage = MagicMock(), MagicMock(), AsyncMock()
    connection.fetchrow = AsyncMock(side_effect=[{"status": "ready", "storage_path": original}, {"image_path": image}])
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    await Repository(pool).sign_asset(owner, document, page if page_image else None, storage)
    storage.sign.assert_awaited_once_with("page-images" if page_image else "documents", image if page_image else original,
                                        "image/png" if page_image else "application/pdf")


async def test_source_integrity_failure_is_a_safe_contract_error_before_url_minting(settings, caplog):
    connection, pool, storage = MagicMock(), MagicMock(), AsyncMock()
    connection.fetchrow = AsyncMock(return_value={"status": "ready", "storage_path": "PRIVATE-FOREIGN-PATH"})
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    async with client_for(settings, repo=Repository(pool), storage=storage) as (client, resources, owner):
        document = uuid4()
        response = await client.get(f"/v1/documents/{document}/content")
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "storage_unavailable"
        assert "PRIVATE" not in response.text
        assert connection.fetchrow.await_args.args[1:] == (owner, document)
    storage.sign.assert_not_awaited()
    assert "source_signing_failed" not in caplog.text


@pytest.mark.parametrize("error", [httpx.ConnectError("PRIVATE-DETAIL"), ValueError("PRIVATE-DETAIL"),
                                   TimeoutError("PRIVATE-DETAIL")])
async def test_upstream_source_signing_failure_emits_safe_monitor_signal(settings, caplog, error):
    connection, pool, storage = MagicMock(), MagicMock(), AsyncMock()
    connection.fetchrow = AsyncMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    storage.sign.side_effect = error
    async with client_for(settings, repo=Repository(pool), storage=storage) as (client, _, owner):
        document = uuid4()
        path = f"/v1/documents/{document}/content"
        connection.fetchrow.return_value = None
        assert (await client.get(path)).status_code == 404
        storage.sign.assert_not_awaited()
        assert "source_signing_failed" not in caplog.text

        connection.fetchrow.return_value = {"status": "ready", "storage_path": f"{owner}/{document}/original.pdf"}
        response = await client.get(path)
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "storage_unavailable"
    records = [record for record in caplog.records if record.getMessage() == "source_signing_failed"]
    assert len(records) == 1
    assert records[0].safe_code == "SOURCE_SIGNING_FAILED"
    assert records[0].exc_info is None
    assert "PRIVATE-DETAIL" not in caplog.text + response.text
    assert str(owner) not in caplog.text
    assert str(document) not in caplog.text


@pytest.mark.parametrize("interrupt", [False, True])
async def test_nested_cleanup_batches_large_lists_and_resumes_without_skipping_or_crossing_owner(settings, interrupt):
    owner, document = str(uuid4()), str(uuid4())
    prefix = f"{owner}/{document}"
    foreign = f"{uuid4()}/{uuid4()}/version/untouched.faiss"
    objects = {f"{prefix}/version/index-{n:04}.faiss" for n in range(2501)} | {foreign}
    deletes, requests = [], []
    failed = False
    def response(request):
        nonlocal failed
        requests.append(request)
        if request.method == "DELETE":
            keys = json.loads(request.content)["prefixes"]
            assert 0 < len(keys) <= 1000 and all(key.startswith(prefix + "/") for key in keys)
            if interrupt and not failed and len(deletes) == 1:
                failed = True
                return httpx.Response(503)
            deletes.append(keys)
            objects.difference_update(keys)
            return httpx.Response(200, json=[])
        bucket = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content)
        assert payload["offset"] == 0
        if bucket != "retrieval-artifacts":
            return httpx.Response(200, json=[])
        children = {}
        for key in sorted(objects):
            relative = key.removeprefix(payload["prefix"] + "/")
            if relative == key:
                continue
            name, slash, remainder = relative.partition("/")
            children[name] = {"name": name, "id": None if slash else "fixture-object"}
        return httpx.Response(200, json=list(children.values())[:payload["limit"]])
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        storage = Storage(settings, client)
        if interrupt:
            with pytest.raises(httpx.HTTPStatusError):
                await storage.purge(owner, document)
            assert len(objects) == 1502 and foreign in objects
        await storage.purge(owner, document)
    assert objects == {foreign}
    assert [len(batch) for batch in deletes] == [1000, 1000, 501]
    assert sum(request.method == "DELETE" for request in requests) == (4 if interrupt else 3)


async def test_hostile_storage_listing_stops_cleanup_before_any_delete(settings):
    seen = []
    def response(request):
        seen.append(request)
        return httpx.Response(200, json=[{"name": "../../foreign/private.pdf", "id": "fixture-object"}])
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        with pytest.raises(APIError):
            await Storage(settings, client).purge("owner", "document")
    assert len(seen) == 1 and seen[0].method == "POST"


@pytest.mark.parametrize("nested", [False, True])
async def test_nonprogressing_storage_lists_fail_closed_instead_of_repeating_cleanup_forever(settings, nested):
    owner, document = "owner", "document"
    requests = []
    def response(request):
        requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(200, json=[])
        payload = json.loads(request.content)
        if nested and payload["prefix"] == f"{owner}/{document}":
            return httpx.Response(200, json=[{"name": "version", "id": None}])
        count = 1000 if nested else 1
        return httpx.Response(200, json=[{"name": f"unchanged-{n}.bin", "id": "fixture"} for n in range(count)])
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        with pytest.raises(ValueError, match="made no progress"):
            await Storage(settings, client).purge(owner, document)
    assert sum(request.method == "DELETE" for request in requests) == 1
    assert len(requests) == (4 if nested else 3)
