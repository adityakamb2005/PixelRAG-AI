"""Private Storage HTTP fixtures only; no live service or model inference."""
import asyncio
import threading
import socket

import httpx
import pytest

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.models import StorageRef
from pixelrag_ai.storage import STORAGE_REPLY_MAX_BYTES, SupabaseObjectStore


REF = StorageRef(bucket="documents", key="owner/document/original.pdf")
DATA = b"explicit-artifact-fixture"


class Stream(httpx.AsyncByteStream):
    def __init__(self, chunks, error=None):
        self.chunks, self.error, self.reads, self.closed = chunks, error, 0, False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.reads += 1
            yield chunk
        if self.error is not None:
            raise self.error

    async def aclose(self):
        self.closed = True


def fixture_store(monkeypatch, handler):
    clients, actual = [], httpx.AsyncClient
    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        assert kwargs["timeout"] == 60
        value = actual(**kwargs)
        clients.append(value)
        return value
    monkeypatch.setattr(httpx, "AsyncClient", client)
    settings = Settings(supabase_url="https://project.supabase.co", supabase_key="sb_secret_fixture-server-key")
    return SupabaseObjectStore(settings, httpx.MockTransport(handler)), clients


def invoke(store, method):
    return store.get(REF, len(DATA)) if method == "GET" else store.put(REF, DATA, "application/pdf")


def assert_failure(call, code="storage_unavailable"):
    with pytest.raises(EngineError) as caught:
        call()
    assert caught.value.code == code
    assert "PRIVATE" not in str(caught.value)
    return caught.value


@pytest.mark.parametrize("size", [0, STORAGE_REPLY_MAX_BYTES])
@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize("status", [200, 201])
def test_upload_acknowledgement_boundaries(monkeypatch, size, declared, status):
    body = b" " * size
    stream = Stream([body[:17], body[17:]])
    def provider(request):
        assert request.headers["accept-encoding"] == "identity"
        assert request.headers["x-upsert"] == "false" and request.content == DATA
        return httpx.Response(status, stream=stream, headers={"Content-Length": str(size)} if declared else {})
    store, clients = fixture_store(monkeypatch, provider)
    store.put(REF, DATA, "application/pdf")
    assert stream.closed and clients[0].is_closed


@pytest.mark.parametrize("status", [200, 400, 409, 503])
@pytest.mark.parametrize("header", [
    [("content-length", str(STORAGE_REPLY_MAX_BYTES + 1))],
    [("content-length", "-1")], [("content-length", "1,1")],
    [("content-length", "9" * 1000)],
    [("content-length", "1"), ("content-length", "1")],
    [("content-encoding", "gzip")], [("content-encoding", "identity, gzip")],
])
def test_bad_upload_reply_headers_never_read_or_verify_duplicate(monkeypatch, status, header):
    stream, calls = Stream([b"PRIVATE Duplicate"]), []
    def provider(request):
        calls.append(request.method)
        return httpx.Response(status, headers=header, stream=stream)
    store, clients = fixture_store(monkeypatch, provider)
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"))
    assert calls == ["POST"] and stream.reads == 0 and stream.closed and clients[0].is_closed


@pytest.mark.parametrize("status", [200, 400, 409, 503])
@pytest.mark.parametrize("length", [None, "1", str(STORAGE_REPLY_MAX_BYTES)])
def test_oversized_actual_upload_reply_fails_before_append_or_duplicate_probe(monkeypatch, status, length):
    import pixelrag_ai.storage as module
    stream, calls, retained = Stream([b"x" * STORAGE_REPLY_MAX_BYTES, b"PRIVATE Duplicate"]), [], []
    original = module.append_chunk
    def bounded(buffer, chunk, maximum, declared):
        try:
            original(buffer, chunk, maximum, declared)
        finally:
            retained.append(len(buffer))
    monkeypatch.setattr(module, "append_chunk", bounded)
    def provider(request):
        calls.append(request.method)
        return httpx.Response(status, stream=stream, headers={} if length is None else {"content-length": length})
    store, clients = fixture_store(monkeypatch, provider)
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"))
    assert calls == ["POST"] and retained and max(retained) <= STORAGE_REPLY_MAX_BYTES
    assert stream.closed and clients[0].is_closed


@pytest.mark.parametrize("status", [200, 400, 409])
@pytest.mark.parametrize("case", ["truncated", "interrupted"])
def test_incomplete_upload_reply_is_not_success_or_duplicate(monkeypatch, status, case):
    stream = Stream([b"Duplicate"], httpx.ReadError("PRIVATE details") if case == "interrupted" else None)
    calls = []
    def provider(request):
        calls.append(request.method)
        return httpx.Response(status, stream=stream, headers={"content-length": "99"} if case == "truncated" else {})
    store, clients = fixture_store(monkeypatch, provider)
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"))
    assert calls == ["POST"] and stream.closed and clients[0].is_closed


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 500])
def test_upload_errors_do_not_leak_remote_text_or_follow_redirects(monkeypatch, status):
    stream, calls = Stream([b"PRIVATE service error"]), []
    def provider(request):
        calls.append(request.method)
        return httpx.Response(status, headers={"location": "https://other.invalid"}, stream=stream)
    store, clients = fixture_store(monkeypatch, provider)
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"))
    assert calls == ["POST"] and stream.closed and clients[0].is_closed


@pytest.mark.parametrize("status", [400, 409])
@pytest.mark.parametrize("identical", [False, True])
def test_duplicate_requires_exact_existing_bytes_without_overwrite(monkeypatch, status, identical):
    replies, calls = [], []
    def provider(request):
        calls.append(request.method)
        body = b'{"error":"Duplicate"}' if request.method == "POST" else (DATA if identical else b"different")
        stream = Stream([body]); replies.append(stream)
        assert request.headers["accept-encoding"] == "identity"
        if request.method == "POST":
            assert request.headers["x-upsert"] == "false" and request.content == DATA
        return httpx.Response(status if request.method == "POST" else 200, stream=stream)
    store, clients = fixture_store(monkeypatch, provider)
    if identical:
        assert store.put(REF, DATA, "application/pdf") is None
    else:
        assert_failure(lambda: store.put(REF, DATA, "application/pdf"), "artifact_conflict")
    assert calls == ["POST", "GET"] and all(reply.closed for reply in replies) and clients[0].is_closed


def test_duplicate_marker_preserves_declared_text_charset(monkeypatch):
    calls = []
    def provider(request):
        calls.append(request.method)
        if request.method == "POST":
            return httpx.Response(400, headers={"content-type": "application/json; charset=utf-16",
                                               "content-encoding": "Identity"},
                                  stream=Stream(['{"error":"Duplicate"}'.encode("utf-16")]))
        return httpx.Response(200, content=DATA)
    store, clients = fixture_store(monkeypatch, provider)
    store.put(REF, DATA, "application/pdf")
    assert calls == ["POST", "GET"] and clients[0].is_closed


@pytest.mark.parametrize("charset", ["base64_codec", "idna"])
def test_unusable_reply_text_charset_fails_safely_without_duplicate_probe(monkeypatch, charset):
    calls, stream = [], Stream([b"PRIVATE Duplicate"])
    def provider(request):
        calls.append(request.method)
        return httpx.Response(400, headers={"content-type": f"text/plain; charset={charset}"}, stream=stream)
    store, clients = fixture_store(monkeypatch, provider)
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"))
    assert calls == ["POST"] and stream.closed and clients[0].is_closed


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("failure", [httpx.ConnectTimeout, httpx.WriteTimeout, httpx.ReadTimeout, httpx.ConnectError])
def test_transport_failure_before_response_is_safe_and_closes_client(monkeypatch, method, failure):
    def provider(_):
        raise failure("PRIVATE transport details")
    store, clients = fixture_store(monkeypatch, provider)
    error = assert_failure(lambda: invoke(store, method))
    assert error.retryable and clients[0].is_closed


@pytest.mark.parametrize("case", ["missing", "failure", "truncated", "compressed", "oversized"])
def test_duplicate_verification_failure_never_accepts_upload(monkeypatch, case):
    streams = []
    def provider(request):
        if request.method == "POST":
            return httpx.Response(409, stream=Stream([b"Duplicate"]))
        stream = Stream([DATA]); streams.append(stream)
        headers = {"content-length": str(len(DATA) + 1)} if case == "truncated" else {}
        if case == "compressed": headers = {"content-encoding": "gzip"}
        if case == "oversized": headers = {"content-length": str(len(DATA) + 2)}
        return httpx.Response({"missing": 404, "failure": 503}.get(case, 200), headers=headers, stream=stream)
    store, clients = fixture_store(monkeypatch, provider)
    expected = {"missing": "artifact_not_found", "oversized": "artifact_too_large"}.get(case, "storage_unavailable")
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"), expected)
    assert all(stream.closed for stream in streams) and clients[0].is_closed


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("phase", ["send", "body", "close"])
def test_absolute_deadline_interrupts_http_and_cleanup_without_sleeps(monkeypatch, method, phase):
    original, scopes = asyncio.timeout, []
    def timeout(seconds):
        assert 0 <= seconds <= 60
        scope = original(seconds); scopes.append(scope); return scope
    monkeypatch.setattr("pixelrag_ai.storage.asyncio.timeout", timeout)
    class Pending(Stream):
        async def __aiter__(self):
            if phase == "body":
                yield b"x"  # HTTPX may coalesce; consumer-only clock checks fail.
                scopes[0].reschedule(asyncio.get_running_loop().time())
                await asyncio.Future()
            else:
                yield DATA
        async def aclose(self):
            self.closed = True
            if phase == "close":
                scopes[0].reschedule(asyncio.get_running_loop().time())
                await asyncio.Future()
    stream = Pending([])
    async def provider(request):
        if phase == "send":
            scopes[0].reschedule(asyncio.get_running_loop().time())
            await asyncio.Future()
        return httpx.Response(200, stream=stream)
    store, clients = fixture_store(monkeypatch, provider)
    error = assert_failure(lambda: invoke(store, method))
    assert error.retryable and "timed out" in error.message
    assert clients[0].is_closed
    if phase != "send": assert stream.closed


def test_duplicate_read_uses_original_upload_deadline(monkeypatch):
    original, scopes, calls, streams = asyncio.timeout, [], [], []
    def timeout(seconds):
        scope = original(seconds); scopes.append(scope); return scope
    monkeypatch.setattr("pixelrag_ai.storage.asyncio.timeout", timeout)
    async def provider(request):
        calls.append(request.method)
        if request.method == "GET":
            scopes[0].reschedule(asyncio.get_running_loop().time())
            await asyncio.Future()
        stream = Stream([b"Duplicate"]); streams.append(stream)
        return httpx.Response(409, stream=stream)
    store, clients = fixture_store(monkeypatch, provider)
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"))
    assert calls == ["POST", "GET"] and clients[0].is_closed and all(s.closed for s in streams)
    # Cleanup uses timeout_at; no fresh whole-operation timeout for the GET.
    assert len(scopes) == 1


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_cancellation_closes_resources_and_propagates(monkeypatch, method):
    class Cancel(Stream):
        async def __aiter__(self):
            asyncio.current_task().cancel()
            await asyncio.sleep(0)
            yield b"unreachable"
    stream = Cancel([])
    store, clients = fixture_store(monkeypatch, lambda _: httpx.Response(200, stream=stream))
    with pytest.raises(asyncio.CancelledError):
        invoke(store, method)
    assert stream.closed and clients[0].is_closed


def test_client_cleanup_failure_prevents_success(monkeypatch):
    scopes, original = [], asyncio.timeout_at
    def timeout_at(deadline):
        scope = original(deadline); scopes.append(scope); return scope
    monkeypatch.setattr("pixelrag_ai.storage.asyncio.timeout_at", timeout_at)
    stream = Stream([b"ack"])
    store, clients = fixture_store(monkeypatch, lambda _: httpx.Response(200, stream=stream))
    factory = httpx.AsyncClient
    def client(**kwargs):
        value = factory(**kwargs)
        close = value.aclose
        async def pending_close():
            await close()
            scopes[-1].reschedule(asyncio.get_running_loop().time())
            await asyncio.Future()
        monkeypatch.setattr(value, "aclose", pending_close)
        return value
    monkeypatch.setattr(httpx, "AsyncClient", client)
    assert_failure(lambda: store.put(REF, DATA, "application/pdf"))
    assert stream.closed and clients[0].is_closed


def test_blocked_native_dns_does_not_hold_up_storage_deadline(monkeypatch):
    release, finished, signal_data, scopes = threading.Event(), threading.Event(), [], []
    original = asyncio.timeout
    def timeout(seconds):
        scope = original(seconds); scopes.append(scope); return scope
    monkeypatch.setattr("pixelrag_ai.storage.asyncio.timeout", timeout)
    def blocked(*args):
        signal_data[0].call_soon_threadsafe(signal_data[1].set)
        release.wait(5)
        finished.set()
        return []
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    async def provider(_):
        loop = asyncio.get_running_loop(); ready = asyncio.Event()
        signal_data.extend([loop, ready])
        resolving = asyncio.create_task(loop.getaddrinfo("fixture.invalid", 443))
        await ready.wait()
        scopes[0].reschedule(loop.time())
        await resolving
        pytest.fail("Timed-out DNS must not return a response")
    store, clients = fixture_store(monkeypatch, provider)
    try:
        assert_failure(lambda: store.get(REF, len(DATA)))
        assert not finished.is_set() and clients[0].is_closed
    finally:
        release.set()
        assert finished.wait(5)
    with pytest.raises(RuntimeError, match="no current event loop"):
        asyncio.get_event_loop()
