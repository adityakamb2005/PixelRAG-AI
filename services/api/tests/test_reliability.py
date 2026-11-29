"""Offline failure/resource guards. No fixture is real GPU or production evidence."""
import asyncio
import json
import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

from pixelrag_api.errors import APIError
from pixelrag_api.main import OwnerRateLimit, create_app
from pixelrag_api.repository import Repository
from pixelrag_api.worker import LostLease, Worker, valid_manifest
from test_boundaries import manifest_fixture
from test_routes import client_for


async def test_body_cap_uses_startup_configuration_before_consuming_upload(settings, monkeypatch):
    settings.max_upload_bytes = 1
    def unexpected_environment_read():
        raise AssertionError("injected resources must not depend on ambient credentials")
    monkeypatch.setattr("pixelrag_api.main.Settings", unexpected_environment_read)
    app = create_app(resources={"config": settings})
    consumed = False
    async def body():
        nonlocal consumed
        consumed = True
        raise AssertionError("oversized upload must be rejected before parsing or auth")
        yield b"unused"
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/v1/documents", content=body(), headers={
            "Content-Length": "70000", "Content-Type": "multipart/form-data; boundary=x",
            "Origin": "http://localhost:3000",
        })
    assert response.status_code == 413 and not consumed
    assert response.json()["error"]["code"] == "upload_too_large"
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


async def test_chunked_overflow_has_cors_and_no_storage_or_database_effect(settings):
    settings.max_upload_bytes = 1
    async with client_for(settings) as (client, resources, _):
        async def chunks():
            yield b'--x\r\nContent-Disposition: form-data; name="file"; filename="f.pdf"\r\nContent-Type: application/pdf\r\n\r\n%PDF-'
            yield b"x" * 70000
            yield b"\r\n--x--\r\n"
        response = await client.post("/v1/documents", content=chunks(), headers={
            "Content-Type": "multipart/form-data; boundary=x", "Origin": "http://localhost:3000",
            "Idempotency-Key": str(uuid4()),
        })
        assert response.status_code == 413
        assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
        resources["storage"].upload.assert_not_called()
        resources["repo"].reserve.assert_not_called()


def test_rate_limiter_memory_is_bounded_without_evicting_active_user_budgets(monkeypatch):
    monkeypatch.setattr("pixelrag_api.main.time.monotonic", lambda: 100.0)
    limiter = OwnerRateLimit(2)
    known = [uuid4() for _ in range(10000)]
    limiter.windows = {owner: (100.0, 1) for owner in known}
    limiter.check(known[0])
    with pytest.raises(APIError) as error:
        limiter.check(uuid4())
    assert error.value.status == 429 and len(limiter.windows) == 10000
    with pytest.raises(APIError):
        limiter.check(known[0])
    monkeypatch.setattr("pixelrag_api.main.time.monotonic", lambda: 161.0)
    newcomer = uuid4()
    limiter.check(newcomer)
    assert limiter.windows == {newcomer: (161.0, 1)}


@pytest.mark.parametrize("section,key,value", [
    ("manifest", "schema_version", True), ("manifest", "schema_version", 1.0),
    ("page", "page_number", True), ("page", "page_number", 1.0),
    ("page", "width", True), ("page", "width", 100.0),
    ("page", "height", float("nan")), ("response", "page_number", True),
    ("response", "height", 100.0), ("vectors", "dimension", 2048.0),
    ("index", "pipeline_fingerprint", {"bad": "not a string"}),
    ("index", "pipeline_fingerprint", "   "),
])
def test_manifest_rejects_json_values_that_only_compare_equal_to_schema_types(section, key, value):
    result, manifest, job = manifest_fixture()
    target = {"manifest": manifest, "page": manifest["pages"][0],
              "response": result["pages"][0], "vectors": manifest["vectors"],
              "index": result["index"]}[section]
    target[key] = value
    with pytest.raises(ValueError):
        valid_manifest(result, manifest, job)


@pytest.mark.parametrize("failure_stage", ["index", "page"])
async def test_incomplete_private_artifacts_never_publish_and_error_logs_are_safe(settings, caplog, failure_stage):
    result, manifest, job = manifest_fixture()
    job.update(id=uuid4(), kind="ingest", storage_path=f"{job['owner_id']}/{job['document_id']}/original.pdf")
    result["manifest"] = {"bucket": "retrieval-artifacts", "key":
                          f"{job['owner_id']}/{job['document_id']}/{job['index_version']}/manifest.json"}
    queue = SimpleNamespace(settings=settings, heartbeat=AsyncMock(), stage=AsyncMock(),
                            publish=AsyncMock(), fail=AsyncMock())
    storage = SimpleNamespace(read_json=AsyncMock(return_value=manifest), verify_object=AsyncMock())
    storage.verify_object.side_effect = ([ValueError("PRIVATE hash/parser detail")] if failure_stage == "index"
                                         else [None, ValueError("PRIVATE page detail")])
    ai = SimpleNamespace(call=AsyncMock(return_value=result))
    with caplog.at_level(logging.WARNING, logger="pixelrag_worker"):
        await Worker(queue, ai, storage).process(job)
    queue.publish.assert_not_awaited()
    queue.fail.assert_awaited_once_with(job, "PROCESSING_FAILED")
    assert "PRIVATE" not in caplog.text
    record = next(record for record in caplog.records if record.message == "job_failed")
    assert record.stage == ("verifying_index" if failure_stage == "index" else "verifying_pages")
    assert record.duration_seconds >= 0 and record.job_id == str(job["id"])


@pytest.mark.parametrize("heartbeat_returned", [False, True])
async def test_lost_heartbeat_cancels_inflight_build_without_retry_or_publication(settings, caplog, heartbeat_returned):
    settings.job_lease_seconds = 0.003  # Test-only clock acceleration; no runtime config change.
    queue = SimpleNamespace(settings=settings, heartbeat=AsyncMock(side_effect=[None, LostLease()]),
                            publish=AsyncMock(), fail=AsyncMock())
    cancelled = asyncio.Event()
    async def unfinished(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    ai = SimpleNamespace(call=unfinished)
    job = {"id": uuid4(), "owner_id": uuid4(), "document_id": uuid4(), "index_version": uuid4(),
           "kind": "ingest", "sha256": "f" * 64, "storage_path": "fixture-only/path"}
    worker = Worker(queue, ai, SimpleNamespace())
    if heartbeat_returned:
        worker._heartbeat = AsyncMock(return_value=None)
    with caplog.at_level(logging.WARNING, logger="pixelrag_worker"):
        async with asyncio.timeout(1):
            await worker.process(job)
    assert cancelled.is_set()
    queue.publish.assert_not_awaited()
    queue.fail.assert_not_awaited()
    assert any(record.message == "job_lease_lost" and record.stage == "building" for record in caplog.records)


@pytest.mark.parametrize("case", ["missing", "failed", "completed", "wrong_document"])
async def test_upload_publication_requires_current_matching_reservation_before_mutation(case):
    owner, document, key = uuid4(), uuid4(), uuid4()
    connection, pool = MagicMock(), MagicMock()
    reservation = None if case == "missing" else {
        "status": case if case in {"failed", "completed"} else "in_progress",
        "resource_ids": json.dumps({"document_id": str(uuid4() if case == "wrong_document" else document)}),
    }
    connection.fetchrow = AsyncMock(return_value=reservation)
    connection.execute = AsyncMock()
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    with pytest.raises(APIError) as error:
        await Repository(pool).create_document(owner, document, "Fixture", "fixture.pdf", 10, "f" * 64, key, 1073741824)
    assert error.value.code == "storage_unavailable"
    connection.execute.assert_not_awaited()
    query = connection.fetchrow.await_args.args
    assert "for update" in query[0] and "owner_id=$1" in query[0]
    assert query[1:] == (owner, key)


@pytest.mark.parametrize("initial_status", ["ready", "deleting"])
async def test_accepted_deletion_survives_worker_removing_row_immediately_after_commit(settings, initial_status):
    document = uuid4()
    stamp = datetime.now(timezone.utc)
    previous = {"id": document, "title": "Fixture", "filename": "fixture.pdf", "status": initial_status,
                "error_code": "PROCESSING_FAILED" if initial_status == "deleting" else None,
                "page_count": 1, "created_at": stamp, "updated_at": stamp}
    tombstone = {**previous, "status": "deleting", "error_code": None}
    connection, pool = MagicMock(), MagicMock()
    connection.fetchrow = AsyncMock(side_effect=[previous, tombstone])
    connection.fetchval = AsyncMock(return_value=False)
    connection.execute = AsyncMock()
    pool.acquire.return_value.__aenter__.return_value = connection
    # Model the legal schedule where cleanup completes before any later read.
    pool.fetchrow = AsyncMock(return_value=None)
    async with client_for(settings, repo=Repository(pool)) as (client, _, owner):
        response = await client.delete(f"/v1/documents/{document}")
        assert response.status_code == 202
        assert response.json()["status"] == "deleting" and response.json()["error_code"] is None
        assert connection.execute.await_args.args[1:3] == (owner, document)
        assert "insert into public.processing_jobs" in connection.execute.await_args.args[0]
        assert (await client.get(f"/v1/documents/{document}")).status_code == 404
