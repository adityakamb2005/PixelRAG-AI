"""HTTP privacy boundary behavior with explicit ASGI/application fixtures."""
import asyncio
import logging
import traceback
from uuid import UUID

import httpx
import pytest
from starlette.responses import StreamingResponse

from pixelrag_api.failure_boundary import APIFailureBoundary
from pixelrag_api.main import RuntimeCORSMiddleware, create_app
from test_routes import client_for


PRIVATE = "PRIVATE-document-provider-password-signed-capability"
ORIGIN = "http://localhost:3000"


def scope(headers=()):
    return {"type": "http", "method": "GET", "path": "/v1/documents", "headers": list(headers),
            "query_string": ("secret=" + PRIVATE).encode()}


async def receive():
    return {"type": "http.request", "body": b"", "more_body": False}


def assert_private_error_absent(error):
    assert PRIVATE not in "".join(traceback.format_exception(error))
    assert error.__suppress_context__ and error.__cause__ is None


@pytest.mark.parametrize("origin", [ORIGIN, "https://unapproved.invalid", None])
async def test_unexpected_route_exception_returns_existing_safe500_without_reraising(settings, caplog, origin):
    async with client_for(settings) as (client, resources, owner):
        resources["repo"].list_rows.side_effect = RuntimeError(PRIVATE)
        with caplog.at_level(logging.ERROR, logger="pixelrag_api"):
            # ASGITransport raises app exceptions by default: a merely redacted
            # ServerErrorMiddleware response would still fail this request.
            response = await client.get("/v1/documents?private=" + PRIVATE,
                                        headers={"Origin": origin} if origin is not None else {})
        assert response.status_code == 500
        error = response.json()["error"]
        assert set(error) == {"code", "message", "request_id", "retryable"}
        assert error["code"] == "internal_error" and error["retryable"] is True
        assert error["message"] == "The request could not be completed."
        UUID(error["request_id"])
        assert response.headers.get("access-control-allow-origin") == (origin if origin == ORIGIN else None)
        if origin == ORIGIN:
            assert response.headers["vary"] == "Origin"
            assert response.headers["access-control-expose-headers"] == "Retry-After"
        assert PRIVATE not in response.text and PRIVATE not in caplog.text
        failures = [record for record in caplog.records if record.message == "request_failed"]
        assert len(failures) == 1 and failures[0].safe_code == "INTERNAL_ERROR"
        assert failures[0].exc_info is None and failures[0].stack_info is None


async def test_auth_validation_and_early_body_limit_keep_existing_status_headers_and_side_effect_guards(settings):
    settings.max_upload_bytes = 1
    async with client_for(settings) as (client, resources, owner):
        denied = await client.get("/v1/documents", headers={"Authorization": "", "Origin": ORIGIN})
        assert denied.status_code == 401 and denied.headers["www-authenticate"] == "Bearer"
        assert denied.headers["access-control-allow-origin"] == ORIGIN
        resources["repo"].list_rows.assert_not_awaited()
        invalid = await client.post("/v1/conversations", json={"document_ids": [PRIVATE]}, headers={"Origin": ORIGIN})
        assert invalid.status_code == 422 and PRIVATE not in invalid.text
        assert invalid.headers["access-control-allow-origin"] == ORIGIN
        consumed = False
        async def body():
            nonlocal consumed
            consumed = True
            raise AssertionError("Oversized request body must not be read")
            yield b"unused"
        oversized = await client.post("/v1/documents", content=body(), headers={
            "content-length": "65538", "content-type": "multipart/form-data; boundary=x", "Origin": ORIGIN})
        assert oversized.status_code == 413 and oversized.json()["error"]["code"] == "upload_too_large"
        assert oversized.headers["access-control-allow-origin"] == ORIGIN and not consumed
        resources["storage"].upload.assert_not_awaited()
        resources["repo"].reserve.assert_not_awaited()


async def test_cors_preflight_failure_is_inside_the_privacy_boundary(settings, monkeypatch):
    def broken_origin(self, origin):
        raise RuntimeError(PRIVATE)
    monkeypatch.setattr(RuntimeCORSMiddleware, "is_allowed_origin", broken_origin)
    async with client_for(settings) as (client, resources, owner):
        response = await client.options("/v1/documents", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"})
    assert response.status_code == 500 and response.json()["error"]["code"] == "internal_error"
    assert response.headers["access-control-allow-origin"] == ORIGIN and PRIVATE not in response.text


@pytest.mark.parametrize("complete", [False, True])
async def test_post_start_failure_has_no_second_response_or_private_traceback(complete):
    sent = []
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        if complete:
            await send({"type": "http.response.body", "body": b"fixture", "more_body": False})
        raise RuntimeError(PRIVATE)
    async def send(message):
        sent.append(message)
    with pytest.raises(RuntimeError) as caught:
        await APIFailureBoundary(app, lambda _: False)(scope(), receive, send)
    assert_private_error_absent(caught.value)
    assert len([message for message in sent if message["type"] == "http.response.start"]) == 1
    assert len(sent) == (2 if complete else 1)


async def test_actual_application_stream_failure_escapes_only_as_sanitized_error(settings):
    app = create_app(settings, {"config": settings})
    @app.get("/fixture-stream")
    async def stream_fixture():
        async def chunks():
            yield b"explicit response fixture"
            raise RuntimeError(PRIVATE)
        return StreamingResponse(chunks())
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://fixture") as client:
        with pytest.raises(RuntimeError) as caught:
            await client.get("/fixture-stream", headers={"Origin": ORIGIN})
    assert_private_error_absent(caught.value)


async def test_fallback_send_failure_has_one_attempt_and_no_private_exception_chain():
    attempts = []
    async def app(*args):
        raise RuntimeError(PRIVATE)
    async def send(message):
        attempts.append(message)
        raise OSError(PRIVATE + " transport")
    with pytest.raises(RuntimeError) as caught:
        await APIFailureBoundary(app, lambda _: True)(scope([(b"origin", ORIGIN.encode())]), receive, send)
    assert_private_error_absent(caught.value)
    assert len(attempts) == 1


@pytest.mark.parametrize("raise_after_disconnect", [False, True])
async def test_observed_disconnect_never_sends_a_response(raise_after_disconnect):
    sent = []
    async def disconnected_receive():
        return {"type": "http.disconnect"}
    async def app(scope, receive, send):
        await receive()
        if raise_after_disconnect:
            raise RuntimeError(PRIVATE)
        await send({"type": "http.response.start", "status": 200, "headers": []})
    async def send(message):
        sent.append(message)
    await APIFailureBoundary(app, lambda _: False)(scope(), disconnected_receive, send)
    assert sent == []


@pytest.mark.parametrize("phase", ["app", "receive", "fallback_send"])
async def test_cancellation_propagates_without_replacement_error(phase):
    sent = []
    async def incoming():
        if phase == "receive": raise asyncio.CancelledError()
        return await receive()
    async def app(scope, receive, send):
        if phase == "receive": await receive()
        if phase == "app": raise asyncio.CancelledError()
        raise RuntimeError(PRIVATE)
    async def send(message):
        sent.append(message)
        raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await APIFailureBoundary(app, lambda _: False)(scope(), incoming, send)
    assert len(sent) == (1 if phase == "fallback_send" else 0)


async def test_non_http_scope_is_passed_through_without_http_response():
    observed = []
    async def app(scope, receive, send):
        observed.append(scope["type"])
    await APIFailureBoundary(app, lambda _: False)({"type": "lifespan"}, None, None)
    assert observed == ["lifespan"]
