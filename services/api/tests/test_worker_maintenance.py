"""Durable worker scheduling fixtures; no database or Storage service is contacted."""
import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from pixelrag_api.worker import Queue, Worker
import pixelrag_api.worker as worker_module


def worker_fixture():
    queue = SimpleNamespace(recover_messages=AsyncMock(), reconcile_uploads=AsyncMock(),
                            expire_requests=AsyncMock(return_value=0),
                            claim=AsyncMock(return_value={"id": uuid4()}))
    worker = Worker(queue, object(), object())
    worker.process = AsyncMock()
    return worker, queue


async def test_claim_continues_if_candidate_is_no_longer_due(settings):
    owner, stale_doc, next_doc, job_id = (uuid4() for _ in range(4))
    connection = MagicMock(execute=AsyncMock())
    pool = MagicMock()
    pool.acquire.return_value.__aenter__.return_value = connection
    connection.fetchrow = AsyncMock(side_effect=[
        {"owner_id": owner, "id": stale_doc}, None,
        {"owner_id": owner, "id": next_doc, "status": "queued", "sha256": "f" * 64,
         "storage_path": f"{owner}/{next_doc}/original.pdf"},
        {"id": job_id, "kind": "ingest", "attempt": 0, "max_attempts": 3},
        {"id": job_id, "document_id": next_doc, "attempt": 1},
    ])

    claimed = await Queue(pool, settings).claim()

    assert claimed["document_id"] == next_doc and claimed["attempt"] == 1
    connection.execute.assert_awaited_once()
    assert connection.execute.await_args.args[1:] == (owner, next_doc)
    assert connection.transaction.call_count == 2


@pytest.mark.parametrize("failed_stage", ["recover_messages", "reconcile_uploads", "expire_requests", "all"])
async def test_maintenance_failure_does_not_block_claim_and_recovers_on_next_tick(caplog, failed_stage):
    worker, queue = worker_fixture()
    for stage in ("recover_messages", "reconcile_uploads", "expire_requests"):
        if failed_stage in {stage, "all"}:
            getattr(queue, stage).side_effect = [RuntimeError("PRIVATE credential/url detail"), None]
    with caplog.at_level(logging.WARNING, logger="pixelrag_worker"):
        assert await worker.tick() is True
        assert await worker.tick() is True
    assert queue.recover_messages.await_count == queue.reconcile_uploads.await_count == 2
    assert queue.expire_requests.await_count == 2
    assert queue.claim.await_count == worker.process.await_count == 2
    queue.reconcile_uploads.assert_awaited_with(worker.storage)
    worker.process.assert_awaited_with(queue.claim.return_value)
    assert "PRIVATE" not in caplog.text
    failures = [record for record in caplog.records if record.message == "maintenance_failed"]
    assert len(failures) == (3 if failed_stage == "all" else 1)
    assert {record.stage for record in failures} == (
        {"recover_messages", "reconcile_uploads", "expire_requests"} if failed_stage == "all" else {failed_stage})
    assert all(record.safe_code == "MAINTENANCE_FAILED" and record.duration_seconds >= 0 for record in failures)


async def test_idle_tick_still_runs_recovery_without_processing_a_job():
    worker, queue = worker_fixture()
    queue.claim.return_value = None
    assert await worker.tick() is False
    queue.recover_messages.assert_awaited_once_with()
    queue.reconcile_uploads.assert_awaited_once_with(worker.storage)
    queue.expire_requests.assert_awaited_once_with()
    queue.claim.assert_awaited_once_with()
    worker.process.assert_not_awaited()


@pytest.mark.parametrize("cancelled_stage", ["recover_messages", "reconcile_uploads", "expire_requests"])
async def test_maintenance_cancellation_stops_tick_and_does_not_claim(cancelled_stage, caplog):
    worker, queue = worker_fixture()
    getattr(queue, cancelled_stage).side_effect = asyncio.CancelledError()
    with caplog.at_level(logging.WARNING, logger="pixelrag_worker"), pytest.raises(asyncio.CancelledError):
        await worker.tick()
    queue.claim.assert_not_awaited()
    worker.process.assert_not_awaited()
    if cancelled_stage == "recover_messages":
        queue.reconcile_uploads.assert_not_awaited()
    if cancelled_stage != "expire_requests":
        queue.expire_requests.assert_not_awaited()
    assert not any(record.message == "maintenance_failed" for record in caplog.records)


async def test_claim_failure_is_not_misreported_as_maintenance_success():
    worker, queue = worker_fixture()
    queue.claim.side_effect = RuntimeError("claim fixture failure")
    with pytest.raises(RuntimeError, match="claim fixture failure"):
        await worker.tick()
    worker.process.assert_not_awaited()


async def test_worker_shutdown_cancellation_still_closes_pool_and_http_client(settings, monkeypatch):
    pool = SimpleNamespace(close=AsyncMock())
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=object())
    client.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(worker_module, "Settings", lambda: settings)
    monkeypatch.setattr(worker_module.asyncpg, "create_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr(worker_module.httpx, "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(worker_module.Worker, "tick", AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await worker_module.run()
    pool.close.assert_awaited_once_with()
    client.__aexit__.assert_awaited_once()
