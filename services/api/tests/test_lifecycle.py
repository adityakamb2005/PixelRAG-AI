"""Lifespan failures and cleanup with no database, HTTP service or credentials."""
import asyncio
import logging
import traceback
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from pixelrag_api import main


PRIVATE = "PRIVATE-startup-password-connection-url"


def lifecycle_fixture(settings, monkeypatch):
    pool = SimpleNamespace(close=AsyncMock())
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=object())
    context.__aexit__ = AsyncMock(return_value=False)
    allocate = AsyncMock(return_value=pool)
    factory = MagicMock(return_value=context)
    monkeypatch.setattr(main, "Settings", lambda: settings)
    monkeypatch.setattr(main.asyncpg, "create_pool", allocate)
    monkeypatch.setattr(main.httpx, "AsyncClient", factory)
    return main.create_app(), pool, context, allocate, factory


def assert_safe_failure(error):
    assert PRIVATE not in "".join(traceback.format_exception(error))
    assert error.__suppress_context__ and error.__cause__ is None


@pytest.mark.parametrize("stage", ["settings", "pool", "client_factory", "client_enter", "resources"])
async def test_startup_errors_are_sanitized_and_allocated_pool_is_closed_once(settings, monkeypatch, caplog, stage):
    app, pool, context, allocate, factory = lifecycle_fixture(settings, monkeypatch)
    if stage == "settings":
        monkeypatch.setattr(main, "Settings", MagicMock(side_effect=ValueError(PRIVATE)))
    elif stage == "pool": allocate.side_effect = RuntimeError(PRIVATE)
    elif stage == "client_factory": factory.side_effect = RuntimeError(PRIVATE)
    elif stage == "client_enter": context.__aenter__.side_effect = RuntimeError(PRIVATE)
    else: monkeypatch.setattr(main, "Repository", MagicMock(side_effect=RuntimeError(PRIVATE)))
    with caplog.at_level(logging.ERROR, logger="pixelrag_api"), pytest.raises(RuntimeError) as caught:
        async with app.router.lifespan_context(app):
            pytest.fail("A failed startup must never yield a running application")
    assert str(caught.value) == "API startup failed."
    assert_safe_failure(caught.value)
    if stage in {"settings", "pool"}:
        pool.close.assert_not_awaited()
        factory.assert_not_called()
    else: pool.close.assert_awaited_once_with()
    if stage == "resources": context.__aexit__.assert_awaited_once()
    else: context.__aexit__.assert_not_awaited()
    records = [record for record in caplog.records if record.message == "startup_failed"]
    assert len(records) == 1 and records[0].safe_code == "STARTUP_FAILED"
    assert records[0].exc_info is None and PRIVATE not in caplog.text


async def test_normal_lifecycle_closes_client_and_pool_once(settings, monkeypatch):
    app, pool, context, allocate, factory = lifecycle_fixture(settings, monkeypatch)
    async with app.router.lifespan_context(app):
        assert app.state.resources["config"] is settings
        assert app.state.resources["ai"].client is context.__aenter__.return_value
        pool.close.assert_not_awaited()
    context.__aenter__.assert_awaited_once_with()
    context.__aexit__.assert_awaited_once()
    pool.close.assert_awaited_once_with()
    assert factory.call_args.kwargs == {"timeout": 30, "follow_redirects": False, "trust_env": False}


async def test_injected_resources_still_bypass_configuration_and_owned_cleanup(monkeypatch):
    forbidden = MagicMock(side_effect=AssertionError("Injected resources must not initialize services"))
    monkeypatch.setattr(main, "Settings", forbidden)
    monkeypatch.setattr(main.asyncpg, "create_pool", forbidden)
    monkeypatch.setattr(main.httpx, "AsyncClient", forbidden)
    resources = {"sentinel": object()}
    app = main.create_app(resources=resources)
    async with app.router.lifespan_context(app):
        assert app.state.resources is resources
    forbidden.assert_not_called()


@pytest.mark.parametrize("stage", ["pool", "client_enter", "running"])
async def test_cancellation_remains_authoritative_and_closes_allocated_pool(settings, monkeypatch, stage):
    app, pool, context, allocate, factory = lifecycle_fixture(settings, monkeypatch)
    cancelled = asyncio.CancelledError()
    if stage == "pool": allocate.side_effect = cancelled
    elif stage == "client_enter": context.__aenter__.side_effect = cancelled
    with pytest.raises(asyncio.CancelledError) as caught:
        async with app.router.lifespan_context(app):
            raise cancelled
    assert caught.value is cancelled
    if stage == "pool": pool.close.assert_not_awaited()
    else: pool.close.assert_awaited_once_with()


@pytest.mark.parametrize("resource", ["client", "pool", "both"])
async def test_cleanup_errors_cannot_replace_running_cancellation(settings, monkeypatch, resource):
    app, pool, context, allocate, factory = lifecycle_fixture(settings, monkeypatch)
    if resource in {"client", "both"}: context.__aexit__.side_effect = RuntimeError(PRIVATE)
    if resource in {"pool", "both"}: pool.close.side_effect = RuntimeError(PRIVATE)
    cancelled = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError) as caught:
        async with app.router.lifespan_context(app):
            raise cancelled
    assert caught.value is cancelled
    pool.close.assert_awaited_once_with()
    if resource in {"client", "both"}: assert caught.value.__suppress_context__


@pytest.mark.parametrize("resource", ["client", "pool"])
async def test_shutdown_cleanup_errors_are_sanitized_and_pool_close_is_attempted(settings, monkeypatch, resource):
    app, pool, context, allocate, factory = lifecycle_fixture(settings, monkeypatch)
    if resource == "client": context.__aexit__.side_effect = RuntimeError(PRIVATE)
    else: pool.close.side_effect = RuntimeError(PRIVATE)
    with pytest.raises(RuntimeError) as caught:
        async with app.router.lifespan_context(app):
            pass
    assert_safe_failure(caught.value)
    assert "PRIVATE" not in str(caught.value)
    pool.close.assert_awaited_once_with()


async def test_startup_and_cleanup_failure_still_have_only_sanitized_traceback(settings, monkeypatch):
    app, pool, context, allocate, factory = lifecycle_fixture(settings, monkeypatch)
    context.__aenter__.side_effect = RuntimeError(PRIVATE)
    pool.close.side_effect = RuntimeError(PRIVATE + " cleanup")
    with pytest.raises(RuntimeError) as caught:
        async with app.router.lifespan_context(app):
            pytest.fail("Failed initialization must not yield")
    assert_safe_failure(caught.value)
    pool.close.assert_awaited_once_with()


async def test_asgi_startup_failed_message_contains_only_the_sanitized_failure(settings, monkeypatch):
    app, pool, context, allocate, factory = lifecycle_fixture(settings, monkeypatch)
    allocate.side_effect = RuntimeError(PRIVATE)
    messages = []
    pending = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])
    async def receive():
        return next(pending)
    async def send(message):
        messages.append(message)
    with pytest.raises(RuntimeError) as caught:
        await app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)
    assert_safe_failure(caught.value)
    assert len(messages) == 1 and messages[0]["type"] == "lifespan.startup.failed"
    assert "API startup failed." in messages[0]["message"] and PRIVATE not in messages[0]["message"]
