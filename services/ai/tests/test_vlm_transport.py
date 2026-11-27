"""Deterministic HTTP fixtures, not provider/inference or grounding evidence."""
import asyncio
import json
import socket
import threading
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.http_limits import READ_CHUNK_SIZE, ResponseLimitError, append_chunk
from pixelrag_ai.models import AnswerRequest, RetrievedPage, StorageRef
from pixelrag_ai.vlm import HostedVLM, VLM_RESPONSE_MAX_BYTES


@pytest.fixture
def request_and_settings():
    source = RetrievedPage(id=uuid4(), document_id=uuid4(), page_id=uuid4(), page_number=12,
                           rank=1, index_version=uuid4(), score=0.4,
                           image=StorageRef(bucket="page-images", key="owner/document/page.png"))
    request = AnswerRequest(owner_id=uuid4(), question="Fixture question", sources=[source], history=[])
    settings = Settings(vlm_base_url="https://provider.invalid/v1", vlm_key="PRIVATE-fixture-key",
                        vlm_model="fixture-only", vlm_timeout=90)
    return request, settings


def envelope(request):
    answer = {"content": "Fixture only; no inference.", "answer_status": "grounded",
              "citation_ids": [str(request.sources[0].id)]}
    return json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}).encode()


class Stream(httpx.AsyncByteStream):
    def __init__(self, chunks, error=None):
        self.chunks, self.error = chunks, error
        self.closed, self.reads = False, 0

    async def __aiter__(self):
        for chunk in self.chunks:
            self.reads += 1
            yield chunk
        if self.error:
            raise self.error

    async def aclose(self):
        self.closed = True


def adapter(request, settings, stream, headers=None, status=200):
    def handler(sent):
        assert sent.headers["accept-encoding"] == "identity"
        assert sent.headers["authorization"] == "Bearer " + settings.vlm_key
        return httpx.Response(status, headers=headers, stream=stream)
    engine = SimpleNamespace(source_bytes=lambda *_: b"explicit-image-fixture-not-a-real-image")
    return HostedVLM(settings, engine, httpx.MockTransport(handler))


@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize("exact_limit", [False, True])
def test_normal_and_exact_limit_response_with_optional_length(request_and_settings, declared, exact_limit):
    request, settings = request_and_settings
    data = envelope(request)
    if exact_limit:
        data += b" " * (VLM_RESPONSE_MAX_BYTES - len(data))
    stream = Stream([data[:17], data[17:]])
    headers = {"content-length": str(len(data))} if declared else {}
    answer = adapter(request, settings, stream, headers).answer(request)
    assert answer.citation_ids == [request.sources[0].id] and stream.closed


@pytest.mark.parametrize("header", [str(VLM_RESPONSE_MAX_BYTES + 1), "9" * 1000, "-1", "bad", "1, 1"])
def test_invalid_or_oversized_declared_length_rejected_without_reading(request_and_settings, header):
    request, settings = request_and_settings
    stream = Stream([b"PRIVATE never read"])
    with pytest.raises(EngineError) as caught:
        adapter(request, settings, stream, {"content-length": header}).answer(request)
    assert caught.value.code == "invalid_vlm_response"
    assert "PRIVATE" not in str(caught.value)
    assert stream.reads == 0 and stream.closed


@pytest.mark.parametrize("encoding", ["gzip", "br", "identity, gzip", ""])
def test_unexpected_encoding_never_enters_decoder(request_and_settings, encoding):
    request, settings = request_and_settings
    stream = Stream([b"PRIVATE not-valid-compressed-bytes"])
    with pytest.raises(EngineError):
        adapter(request, settings, stream, {"content-encoding": encoding}).answer(request)
    assert stream.reads == 0 and stream.closed


def test_case_insensitive_identity_encoding_is_supported(request_and_settings):
    request, settings = request_and_settings
    stream = Stream([envelope(request)])
    assert adapter(request, settings, stream, {"content-encoding": "Identity"}).answer(request).citation_ids
    assert stream.closed


@pytest.mark.parametrize("length", [None, "1"])
def test_oversized_stream_does_not_trust_small_or_absent_length(request_and_settings, length):
    request, settings = request_and_settings
    stream = Stream([b" " * READ_CHUNK_SIZE] * (VLM_RESPONSE_MAX_BYTES // READ_CHUNK_SIZE + 1))
    with pytest.raises(EngineError) as caught:
        adapter(request, settings, stream, {} if length is None else {"content-length": length}).answer(request)
    assert caught.value.code == "invalid_vlm_response" and stream.closed


def test_byte_budget_rejection_does_not_grow_buffer():
    body = bytearray(b"123")
    with pytest.raises(ResponseLimitError):
        append_chunk(body, b"45", 4, None)
    assert body == b"123"
    with pytest.raises(ResponseLimitError):
        append_chunk(body, b"4", 10, 3)
    assert body == b"123"


@pytest.mark.parametrize("case", ["truncated_length", "malformed_json", "deep_json", "interrupted", "status"])
def test_invalid_responses_close_stream_without_leaking_body(request_and_settings, case):
    request, settings = request_and_settings
    data, headers, status, error = envelope(request), {}, 200, None
    if case == "truncated_length": headers = {"content-length": str(len(data) + 1)}
    elif case == "malformed_json": data = b"PRIVATE-not-json"
    elif case == "deep_json": data = b"[" * 2000 + b"0" + b"]" * 2000
    elif case == "interrupted": error = httpx.ReadError("PRIVATE provider message")
    elif case == "status": status = 503
    stream = Stream([data], error)
    with pytest.raises(EngineError) as caught:
        adapter(request, settings, stream, headers, status).answer(request)
    assert "PRIVATE" not in str(caught.value) and stream.closed


@pytest.mark.parametrize("phase", ["headers", "body"])
def test_absolute_deadline_interrupts_pending_io_without_wall_clock_sleeps(request_and_settings, monkeypatch, phase):
    request, settings = request_and_settings
    real_timeout, deadlines, clients = asyncio.timeout, [], []
    def capture_timeout(seconds):
        assert 0 <= seconds <= settings.vlm_timeout
        deadline = real_timeout(seconds)
        deadlines.append(deadline)
        return deadline
    monkeypatch.setattr("pixelrag_ai.vlm.asyncio.timeout", capture_timeout)
    class Drip(Stream):
        async def __aiter__(self):
            # Less than a coalesced HTTPX chunk. An elapsed-time check in the
            # consumer alone cannot interrupt this blocked read.
            yield b"{"
            deadlines[-1].reschedule(asyncio.get_running_loop().time())
            await asyncio.Future()
    stream = Drip([])
    async def provider(_):
        if phase == "headers":
            deadlines[-1].reschedule(asyncio.get_running_loop().time())
            await asyncio.Future()
        return httpx.Response(200, stream=stream)
    actual = httpx.AsyncClient
    def capture_client(**kwargs):
        client = actual(**kwargs); clients.append(client); return client
    monkeypatch.setattr("pixelrag_ai.vlm.httpx.AsyncClient", capture_client)
    engine = SimpleNamespace(source_bytes=lambda *_: b"explicit-image-fixture")
    with pytest.raises(EngineError) as caught:
        HostedVLM(settings, engine, httpx.MockTransport(provider)).answer(request)
    assert caught.value.code == "ai_timeout" and caught.value.status == 504
    assert clients[0].is_closed
    if phase == "body": assert stream.closed


def test_cancellation_propagates_and_closes_response_and_client(request_and_settings, monkeypatch):
    request, settings = request_and_settings
    class Cancel(Stream):
        async def __aiter__(self):
            asyncio.current_task().cancel()
            await asyncio.sleep(0)
            yield b"unreachable"
    stream, clients, actual = Cancel([]), [], httpx.AsyncClient
    def capture_client(**kwargs):
        client = actual(**kwargs); clients.append(client); return client
    monkeypatch.setattr("pixelrag_ai.vlm.httpx.AsyncClient", capture_client)
    with pytest.raises(asyncio.CancelledError):
        adapter(request, settings, stream).answer(request)
    assert stream.closed and clients[0].is_closed


def test_blocked_dns_does_not_delay_deadline_in_runner_shutdown(request_and_settings, monkeypatch):
    request, settings = request_and_settings
    release, started, finished = threading.Event(), threading.Event(), threading.Event()
    loop_ready, deadlines = [], []
    actual_timeout = asyncio.timeout
    def capture_timeout(seconds):
        scope = actual_timeout(seconds); deadlines.append(scope); return scope
    monkeypatch.setattr("pixelrag_ai.vlm.asyncio.timeout", capture_timeout)
    def blocked_dns(*args):
        started.set()
        loop_ready[0].call_soon_threadsafe(loop_ready[1].set)
        release.wait(5)  # Safety ceiling only; assertion checks ordering, not latency.
        finished.set()
        return []
    monkeypatch.setattr(socket, "getaddrinfo", blocked_dns)
    async def provider(_):
        loop = asyncio.get_running_loop(); signal = asyncio.Event()
        loop_ready.extend([loop, signal])
        resolving = asyncio.create_task(loop.getaddrinfo("fixture.invalid", 443))
        await signal.wait()
        deadlines[0].reschedule(loop.time())
        await resolving
        pytest.fail("Cancelled DNS must not reach a provider response")
    engine = SimpleNamespace(source_bytes=lambda *_: b"explicit-image-fixture")
    try:
        with pytest.raises(EngineError) as caught:
            HostedVLM(settings, engine, httpx.MockTransport(provider)).answer(request)
        assert caught.value.code == "ai_timeout" and started.is_set()
        assert not finished.is_set()
    finally:
        release.set()
        assert finished.wait(5)


def test_resolver_capacity_remains_held_until_native_work_finishes(monkeypatch):
    from pixelrag_ai import vlm_runtime
    from concurrent.futures import Future
    # A deterministic stand-in for four already-running native calls. Cancelled
    # coroutine awaiters must not free slots or create an unbounded executor queue.
    pending = []
    class Executor:
        def submit(self, *args):
            future = Future(); future.set_running_or_notify_cancel(); pending.append(future)
            return future
    monkeypatch.setattr(vlm_runtime, "_resolver", Executor())
    monkeypatch.setattr(vlm_runtime, "_slots", threading.BoundedSemaphore(4))
    async def probe():
        tasks = [asyncio.create_task(vlm_runtime._getaddrinfo("fixture.invalid", 443)) for _ in range(4)]
        await asyncio.sleep(0)
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with pytest.raises(socket.gaierror):
            await vlm_runtime._getaddrinfo("fixture.invalid", 443)
        assert len(pending) == 4
        for future in pending: future.set_result([])
    asyncio.run(probe())


def test_stalled_close_cannot_extend_expired_request_budget(request_and_settings, monkeypatch):
    request, settings = request_and_settings
    scopes, close_cancelled = [], []
    actual_timeout = asyncio.timeout
    def capture_timeout(seconds):
        scope = actual_timeout(seconds); scopes.append(scope); return scope
    monkeypatch.setattr("pixelrag_ai.vlm.asyncio.timeout", capture_timeout)
    class SlowClose(Stream):
        async def __aiter__(self):
            scopes[0].reschedule(asyncio.get_running_loop().time())
            await asyncio.Future()
            yield b"unreachable"
        async def aclose(self):
            self.closed = True
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                close_cancelled.append(True)
                raise
    stream = SlowClose([])
    with pytest.raises(EngineError) as caught:
        adapter(request, settings, stream).answer(request)
    assert caught.value.code == "ai_timeout" and stream.closed and close_cancelled


def test_completed_body_does_not_succeed_when_client_cleanup_exceeds_budget(request_and_settings, monkeypatch):
    request, settings = request_and_settings
    scopes, clients = [], []
    actual_timeout, actual_client = asyncio.timeout, httpx.AsyncClient
    def capture_timeout(seconds):
        scope = actual_timeout(seconds); scopes.append(scope); return scope
    monkeypatch.setattr("pixelrag_ai.vlm.asyncio.timeout", capture_timeout)
    def client_factory(**kwargs):
        client = actual_client(**kwargs); clients.append(client)
        close = client.aclose
        async def slow_close():
            await close()
            scopes[-1].reschedule(asyncio.get_running_loop().time())
            await asyncio.Future()
        monkeypatch.setattr(client, "aclose", slow_close)
        return client
    monkeypatch.setattr("pixelrag_ai.vlm.httpx.AsyncClient", client_factory)
    stream = Stream([envelope(request)])
    with pytest.raises(EngineError) as caught:
        adapter(request, settings, stream).answer(request)
    assert caught.value.code == "ai_timeout" and stream.closed and clients[0].is_closed


def test_synchronous_bridge_does_not_leave_closed_current_event_loop(request_and_settings):
    request, settings = request_and_settings
    assert adapter(request, settings, Stream([envelope(request)])).answer(request).citation_ids
    with pytest.raises(RuntimeError, match="no current event loop"):
        asyncio.get_event_loop()


def test_maximum_answer_characters_fit_double_escaped_provider_envelope(request_and_settings):
    request, settings = request_and_settings
    text = "\U0001f600" * 16000
    inner = json.dumps({"content": text, "answer_status": "grounded",
                        "citation_ids": [str(request.sources[0].id)]}, ensure_ascii=True)
    data = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": inner}}]},
                      ensure_ascii=True).encode()
    assert len(data) < VLM_RESPONSE_MAX_BYTES
    stream = Stream([data])
    assert adapter(request, settings, stream).answer(request).content == text
    assert stream.closed
