"""Private ASGI wire limits with synthetic bodies; no GPU, Storage or providers."""
import asyncio
import json
from uuid import uuid4

import pytest

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.main import create_app
from pixelrag_ai.models import AnswerResponse
from pixelrag_ai.request_limits import PRIVATE_REQUEST_LIMITS, PrivateRequestBodyLimit


TOKEN = "fixture-private-service-token-0123456789"


def run_request(app, events, headers=(), path="/", receive_error=None, root_path=""):
    output, delivered = [], []
    pending = iter(events)

    async def receive():
        if receive_error is not None:
            raise receive_error
        event = next(pending)
        delivered.append(event)
        return event

    async def send(message):
        output.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "scheme": "http", "method": "POST", "path": path, "raw_path": path.encode(),
             "root_path": root_path, "query_string": b"", "headers": list(headers),
             "server": ("fixture", 8001), "client": ("fixture", 10000)}
    asyncio.run(app(scope, receive, send))
    return output, delivered


def body_event(body, more=False):
    return {"type": "http.request", "body": body, "more_body": more}


def response(output):
    starts = [event for event in output if event["type"] == "http.response.start"]
    assert len(starts) == 1
    content = b"".join(event.get("body", b"") for event in output if event["type"] == "http.response.body")
    return starts[0]["status"], content


def count_app(accepted):
    async def app(scope, receive, send):
        while True:
            message = await receive()
            accepted.append(len(message["body"]))
            if not message.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"fixture"})
    return app


def assert_safe_error(output, status, code):
    actual, data = response(output)
    assert actual == status
    value = json.loads(data)["error"]
    assert set(value) == {"code", "message", "request_id", "retryable"}
    assert value["code"] == code and value["retryable"] is False
    assert b"PRIVATE" not in data


@pytest.mark.parametrize("headers", [(), ((b"content-length", b"8"),),
                                     ((b"content-length", b" 8\t"),), ((b"transfer-encoding", b"chunked"),)])
def test_exact_stream_boundary_and_absent_length_are_accepted_without_middleware_buffering(headers):
    accepted = []
    app = PrivateRequestBodyLimit(count_app(accepted), limits={"/": 8})
    output, _ = run_request(app, [body_event(b"abc", True), body_event(b"defgh")], headers)
    assert response(output) == (200, b"fixture") and accepted == [3, 5]


@pytest.mark.parametrize("length", [b"9", b"99999999999999999999"])
def test_declared_oversize_is_rejected_without_receiving_or_calling_downstream(length):
    async def unreachable(*args):
        pytest.fail("Oversized declared body reached downstream")
    app = PrivateRequestBodyLimit(unreachable, limits={"/": 8})
    output, delivered = run_request(app, [], [(b"content-length", length)])
    assert not delivered
    assert_safe_error(output, 413, "request_too_large")


@pytest.mark.parametrize("headers", [
    [(b"content-length", b"")], [(b"content-length", b"-1")], [(b"content-length", b"+1")],
    [(b"content-length", b"1,1")], [(b"content-length", b"1e2")], [(b"content-length", b"1\x00")],
    [(b"content-length", b"1" * 21)], [(b"content-length", "١".encode())],
    [(b"content-length", b"1"), (b"Content-Length", b"1")],
    [(b"content-length", b"1"), (b"transfer-encoding", b"chunked")],
])
def test_invalid_or_ambiguous_lengths_are_safe_early_400(headers):
    async def unreachable(*args):
        pytest.fail("Invalid declared framing reached downstream")
    output, delivered = run_request(PrivateRequestBodyLimit(unreachable, limits={"/": 8}), [], headers)
    assert not delivered
    assert_safe_error(output, 400, "invalid_request_body")


@pytest.mark.parametrize("length", [None, b"1", b"8"])
def test_actual_oversize_is_rejected_before_forwarding_the_overflow_chunk(length):
    accepted = []
    headers = [] if length is None else [(b"content-length", length)]
    app = PrivateRequestBodyLimit(count_app(accepted), limits={"/": 8})
    events = [body_event(b"P", True), body_event(b"RIVATE!!")]
    output, _ = run_request(app, events, headers)
    assert accepted == [1]
    assert_safe_error(output, 413, "request_too_large")


@pytest.mark.parametrize("declared,body", [(b"0", b"P"), (b"2", b"P"), (b"1", b"")])
def test_misleading_length_is_rejected_even_when_body_is_under_the_cap(declared, body):
    accepted = []
    output, _ = run_request(PrivateRequestBodyLimit(count_app(accepted), limits={"/": 8}),
                            [body_event(body)], [(b"content-length", declared)])
    assert not accepted
    assert_safe_error(output, 400, "invalid_request_body")


@pytest.mark.parametrize("encoding", [b"gzip", b"br", b"identity, gzip", b""])
def test_compressed_request_body_is_not_decoded_or_parsed(encoding):
    async def unreachable(*args):
        pytest.fail("Unsupported encoding reached downstream")
    output, delivered = run_request(PrivateRequestBodyLimit(unreachable), [], [(b"content-encoding", encoding)])
    assert not delivered
    assert_safe_error(output, 415, "unsupported_request_encoding")


def test_disconnect_stops_receive_without_sending_a_response():
    accepted = []
    app = PrivateRequestBodyLimit(count_app(accepted), limits={"/": 8})
    output, delivered = run_request(app, [body_event(b"a", True), {"type": "http.disconnect"}])
    assert output == [] and len(delivered) == 2 and accepted == [1]


def test_receive_cancellation_propagates_without_sending_an_error():
    output = []
    async def receive():
        raise asyncio.CancelledError()
    async def send(event):
        output.append(event)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(PrivateRequestBodyLimit(count_app([]))(
            {"type": "http", "path": "/", "headers": []}, receive, send))
    assert not output


def test_rejected_stream_stays_rejected_without_consuming_more_events():
    calls = 0
    async def consumer(scope, receive, send):
        for _ in range(2):
            try:
                await receive()
            except Exception:
                pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"unexpected"})
    async def receive():
        nonlocal calls
        calls += 1
        return body_event(b"PRIVATE-OVERSIZED")
    output = []
    async def send(message):
        output.append(message)
    asyncio.run(PrivateRequestBodyLimit(consumer, limits={"/": 8})(
        {"type": "http", "path": "/", "headers": []}, receive, send))
    assert calls == 1
    assert_safe_error(output, 413, "request_too_large")


class Fixtures:
    def __init__(self):
        self.answers = []

    def answer(self, request):
        self.answers.append(request)
        return AnswerResponse(content="Contract fixture, not inference.", answer_status="insufficient_evidence",
                              citation_ids=[], model="fixture")


def endpoint_fixture():
    fixtures = Fixtures()
    app = create_app(Settings(service_token=TOKEN), engine=object(), vlm=fixtures)
    return app, fixtures


def auth_headers():
    return [(b"authorization", ("Bearer " + TOKEN).encode()), (b"content-type", b"application/json")]


def test_fastapi_preserves_size_error_when_its_json_reader_catches_receive_failure():
    app, fixtures = endpoint_fixture()
    app.add_middleware(PrivateRequestBodyLimit, limits={"/internal/v1/answers": 8})
    output, _ = run_request(app, [body_event(b"{", True), body_event(b"PRIVATE-OVERFLOW")],
                            auth_headers(), "/internal/v1/answers")
    assert not fixtures.answers
    assert_safe_error(output, 413, "request_too_large")


def test_fastapi_disconnect_does_not_invoke_vlm_or_send_response():
    app, fixtures = endpoint_fixture()
    output, _ = run_request(app, [body_event(b"{", True), {"type": "http.disconnect"}],
                            auth_headers(), "/internal/v1/answers")
    assert not output and not fixtures.answers


@pytest.mark.parametrize("authorized", [True, False])
def test_valid_private_request_still_requires_service_authentication(authorized):
    app, fixtures = endpoint_fixture()
    body = json.dumps({"owner_id": str(uuid4()), "question": "Fixture?", "sources": [], "history": []}).encode()
    headers = auth_headers() if authorized else [(b"content-type", b"application/json")]
    output, _ = run_request(app, [body_event(body)], headers, "/internal/v1/answers")
    assert response(output)[0] == (200 if authorized else 401)
    assert len(fixtures.answers) == int(authorized)


def test_maximum_answer_schema_with_surrogate_escaped_unicode_fits_the_wire_cap():
    app, fixtures = endpoint_fixture()
    source = {"id": str(uuid4()), "document_id": str(uuid4()), "page_id": str(uuid4()),
              "page_number": 100, "rank": 10, "index_version": str(uuid4()),
              "image": {"bucket": "page-images", "key": "😀" * 1024}, "score": 0.5,
              "bbox": [0.0, 0.0, 1.0, 1.0]}
    request = {"owner_id": str(uuid4()), "question": "😀" * 8000,
               "history": [{"role": "user", "content": "😀" * 16000} for _ in range(20)],
               "sources": [source for _ in range(10)]}
    body = json.dumps(request, ensure_ascii=True).encode()
    assert 4_000_000 < len(body) < PRIVATE_REQUEST_LIMITS["/internal/v1/answers"]
    output, _ = run_request(app, [body_event(body)], auth_headers() + [(b"content-length", str(len(body)).encode())],
                            "/internal/v1/answers")
    assert response(output)[0] == 200 and len(fixtures.answers) == 1


def test_mounted_private_service_uses_endpoint_cap_after_root_path_prefix():
    app, fixtures = endpoint_fixture()
    body = json.dumps({"owner_id": str(uuid4()), "question": "😀" * 8000,
                       "sources": [], "history": []}, ensure_ascii=True).encode()
    assert 16 * 1024 < len(body) < PRIVATE_REQUEST_LIMITS["/internal/v1/answers"]
    output, _ = run_request(app, [body_event(body)], auth_headers(), "/private/internal/v1/answers",
                            root_path="/private")
    assert response(output)[0] == 200 and len(fixtures.answers) == 1


def test_invalid_json_keeps_existing_safe_validation_contract():
    app, fixtures = endpoint_fixture()
    output, _ = run_request(app, [body_event(b'{"PRIVATE":')], auth_headers(), "/internal/v1/answers")
    assert_safe_error(output, 422, "validation_error")
    assert not fixtures.answers


@pytest.mark.parametrize("operation", ["build", "retrieve"])
def test_maximum_escaped_build_and_retrieve_payloads_reach_validated_engine(operation):
    class EngineFixture:
        called = False
        def build(self, request):
            assert len(request.source.key) == 1024
            self.called = True
            raise EngineError("fixture_stop", "Fixture stops before inference.", 503)
        def retrieve(self, request):
            assert len(request.query) == 8000 and len(request.indexes) == 10
            self.called = True
            raise EngineError("fixture_stop", "Fixture stops before inference.", 503)
    engine = EngineFixture()
    app = create_app(Settings(service_token=TOKEN), engine=engine)
    if operation == "build":
        path = "/internal/v1/indexes/build"
        payload = {"owner_id": str(uuid4()), "document_id": str(uuid4()), "index_version": str(uuid4()),
                   "source": {"bucket": "documents", "key": "\U0001f600" * 1024}, "sha256": "a" * 64}
    else:
        path = "/internal/v1/retrieve"
        payload = {"owner_id": str(uuid4()), "query": "\U0001f600" * 8000, "top_k": 10,
                   "indexes": [{"document_id": str(uuid4()), "index_version": str(uuid4()),
                                "pipeline_fingerprint": "f" * 64} for _ in range(10)]}
    body = json.dumps(payload, ensure_ascii=True).encode()
    assert len(body) < PRIVATE_REQUEST_LIMITS[path]
    output, _ = run_request(app, [body_event(body)], auth_headers(), path)
    assert response(output)[0] == 503 and engine.called
