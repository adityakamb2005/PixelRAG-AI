"""Internal transport isolation only; no live GPU/provider or database calls."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from pixelrag_api import main, worker


@pytest.mark.parametrize("component", ["api", "worker"])
async def test_service_clients_ignore_environment_proxy_routes(settings, monkeypatch, component):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://untrusted-proxy.invalid:3128")
    monkeypatch.setenv("NO_PROXY", "")
    actual_client = httpx.AsyncClient
    clients = []

    def capture_client(*args, **kwargs):
        client = actual_client(*args, **kwargs)
        clients.append(client)
        return client

    pool = MagicMock(close=AsyncMock())
    monkeypatch.setattr(main.asyncpg, "create_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr(main.httpx, "AsyncClient", capture_client)
    if component == "api":
        app = main.create_app(settings)
        async with app.router.lifespan_context(app):
            assert app.state.resources["ai"].client is clients[0]
    else:
        # Recovery failures are now retried independently; cancellation remains
        # the intentional shutdown signal and must still close both resources.
        queue = MagicMock(recover_messages=AsyncMock(side_effect=asyncio.CancelledError))
        monkeypatch.setattr(worker, "Settings", lambda: settings)
        monkeypatch.setattr(worker, "Queue", lambda *_: queue)
        with pytest.raises(asyncio.CancelledError):
            await worker.run()
    assert len(clients) == 1
    assert clients[0].trust_env is False and clients[0].follow_redirects is False
    # The locked HTTPX client must have no environment-proxy mounts, not just a
    # coincidentally matching NO_PROXY exception for the Docker AI hostname.
    assert clients[0]._mounts == {}
    assert clients[0].is_closed
    pool.close.assert_awaited_once()
