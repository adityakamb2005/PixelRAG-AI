"""Privacy and correlation checks using explicit ASGI/inference fixtures."""
import asyncio
import json
import logging
import traceback
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import httpx
import pytest

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.main import create_app
from pixelrag_ai.models import AnswerResponse, RetrieveResponse
from pixelrag_ai.telemetry import RequestTelemetry, configure_events, log
from pixelrag_ai.vlm import HostedVLM


TOKEN = "fixture-service-token-with-at-least-32-characters"
PRIVATE = "PRIVATE-document-question-token-signed-url"


@pytest.fixture
def events():
    values = []
    class Collector(logging.Handler):
        def emit(self, record):
            values.append(json.loads(record.getMessage()))
    collector = Collector()
    log.addHandler(collector)
    try:
        yield values
    finally:
        log.removeHandler(collector)


def client_fixture(*, broken=False):
    class AnswerFixture:
        calls = 0
        def answer(self, request):
            self.calls += 1
            if broken:
                raise RuntimeError(PRIVATE)
            return AnswerResponse(content="Fixture only.", answer_status="insufficient_evidence",
                                  citation_ids=[], model="fixture")
    fixture = AnswerFixture()
    app = create_app(Settings(service_token=TOKEN), engine=object(), vlm=fixture)
    return TestClient(app), fixture


def payload():
    return {"owner_id": str(uuid4()), "question": PRIVATE, "sources": [], "history": []}


@pytest.mark.parametrize("case,status,operation", [
    ("answer", 200, "answer"), ("auth", 401, "answer"),
    ("validation", 422, "answer"), ("oversize", 413, "answer"),
    ("internal", 500, "answer"), ("health", 200, "health"),
    ("unknown", 404, "unmatched"),
])
def test_closed_json_fields_and_error_correlation_exclude_private_input(events, case, status, operation):
    client, fixture = client_fixture(broken=case == "internal")
    headers = {"authorization": "Bearer " + TOKEN, "x-request-id": PRIVATE}
    if case == "health":
        response = client.get("/healthz?token=" + PRIVATE, headers=headers)
    elif case == "unknown":
        response = client.get("/" + PRIVATE + "?signed=" + PRIVATE, headers=headers)
    else:
        body = payload()
        if case == "auth": headers["authorization"] = "Bearer " + PRIVATE
        if case == "validation": body["owner_id"] = PRIVATE
        if case == "oversize": headers["content-length"] = str(4 * 1024 * 1024 + 1)
        response = client.post("/internal/v1/answers?secret=" + PRIVATE, json=body, headers=headers)
    assert response.status_code == status
    assert len(events) == 1
    event = events[0]
    assert set(event) == {"event", "request_id", "operation", "method", "status_code", "outcome", "duration_seconds"}
    assert event["event"] == "private_http_completed" and event["operation"] == operation
    assert event["status_code"] == status and event["duration_seconds"] >= 0
    UUID(event["request_id"])
    assert PRIVATE not in json.dumps(events) and TOKEN not in json.dumps(events)
    if status in {401, 413, 422, 500}:
        assert response.json()["error"]["request_id"] == event["request_id"]
        assert PRIVATE not in response.text
    if case in {"auth", "validation", "oversize"}:
        assert fixture.calls == 0
    if case == "internal":
        assert event["outcome"] == "failed"
        assert response.json()["error"]["code"] == "internal_error"


def run_asgi(app, receive):
    sent = []
    async def send(message):
        sent.append(message)
    scope = {"type": "http", "method": "POST", "path": "/internal/v1/answers", "headers": [],
             "query_string": ("secret=" + PRIVATE).encode()}
    asyncio.run(RequestTelemetry(app)(scope, receive, send))
    return sent


@pytest.mark.parametrize("cancel", [False, True])
def test_disconnect_and_cancellation_are_observable_without_swallowing_cancel(events, cancel):
    async def receive():
        if cancel:
            raise asyncio.CancelledError()
        return {"type": "http.disconnect"}
    async def app(scope, receive, send):
        await receive()
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            run_asgi(app, receive)
    else:
        assert run_asgi(app, receive) == []
    assert len(events) == 1 and events[0]["status_code"] is None
    assert events[0]["outcome"] == ("cancelled" if cancel else "disconnected")


def test_failure_after_response_start_never_sends_second_status_or_raw_exception(events):
    sent = []
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError(PRIVATE)
    async def receive():
        return {"type": "http.request", "body": b""}
    async def send(message):
        sent.append(message)
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(RequestTelemetry(app)({"type": "http", "method": PRIVATE, "path": "/" + PRIVATE}, receive, send))
    assert PRIVATE not in str(caught.value) and caught.value.__suppress_context__
    assert len(sent) == 1 and events[0]["outcome"] == "failed"
    assert events[0]["method"] == "OTHER" and events[0]["operation"] == "unmatched"


def test_failure_while_sending_error_suppresses_original_private_exception(events):
    attempts = []
    async def app(scope, receive, send):
        raise RuntimeError(PRIVATE)
    async def receive():
        return {"type": "http.disconnect"}
    async def send(message):
        attempts.append(message)
        raise OSError("PRIVATE transport detail")
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(RequestTelemetry(app)({"type": "http", "method": "POST", "path": "/internal/v1/answers"}, receive, send))
    assert len(attempts) == 1 and caught.value.__suppress_context__
    formatted = "".join(traceback.format_exception(caught.value))
    assert PRIVATE not in formatted and "PRIVATE transport detail" not in formatted
    assert events[0]["outcome"] == "failed"


def test_mounted_paths_use_safe_operation_names_and_logger_configuration_is_idempotent(events):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"fixture"})
    async def receive():
        return {"type": "http.request", "body": b""}
    async def send(message):
        pass
    configure_events(); configure_events()
    assert len([handler for handler in log.handlers if handler.name == "pixelrag-safe-json"]) == 1
    asyncio.run(RequestTelemetry(app)({"type": "http", "method": "POST", "path": "/private/internal/v1/retrieve",
                                      "root_path": "/private"}, receive, send))
    assert events[0]["operation"] == "retrieve"


@pytest.mark.parametrize("case", ["empty", "hit", "unauthenticated"])
def test_only_authorized_successful_retrieval_reports_whether_it_was_empty(events, case):
    class Engine:
        def retrieve(self, request):
            assert case != "unauthenticated"
            hits = [] if case == "empty" else [{
                "id": uuid4(), "document_id": uuid4(), "page_id": uuid4(), "page_number": 1,
                "rank": 1, "index_version": uuid4(), "image": {"bucket": "page-images", "key": PRIVATE}, "score": 0.5,
            }]
            return RetrieveResponse.model_validate({"hits": hits})

    client = TestClient(create_app(Settings(service_token=TOKEN), engine=Engine()))
    headers = {} if case == "unauthenticated" else {"authorization": "Bearer " + TOKEN}
    response = client.post("/internal/v1/retrieve", headers=headers, json={
        "owner_id": str(uuid4()), "query": PRIVATE, "top_k": 1,
        "indexes": [{"document_id": str(uuid4()), "index_version": str(uuid4()), "pipeline_fingerprint": PRIVATE}],
    })
    assert len(events) == 1
    if case == "unauthenticated":
        assert response.status_code == 401 and "empty_retrieval" not in events[0]
    else:
        assert response.status_code == 200 and events[0]["empty_retrieval"] is (case == "empty")
    assert PRIVATE not in json.dumps(events)


@pytest.mark.parametrize("code,status", [("ai_timeout", 504), ("invalid_vlm_response", 502), (PRIVATE, 502)])
def test_answer_request_failure_fields_are_allowlisted(events, code, status):
    class FailedVLM:
        def answer(self, request):
            raise EngineError(code, PRIVATE, status)

    app = create_app(Settings(service_token=TOKEN), engine=object(), vlm=FailedVLM())
    reply = TestClient(app).post("/internal/v1/answers", headers={"authorization": "Bearer " + TOKEN}, json=payload())
    assert reply.status_code == status and len(events) == 1
    assert events[0].get("failure_code") == (None if code == PRIVATE else code)
    assert PRIVATE not in json.dumps(events)


@pytest.mark.parametrize("case,exception", [
    ("ok", None), ("timeout", httpx.ReadTimeout), ("transport_error", httpx.HTTPStatusError),
    ("invalid_response", ValueError), ("cancelled", asyncio.CancelledError),
])
def test_provider_measurement_uses_actual_transport_and_only_safe_dimensions(events, case, exception):
    def provider(request):
        if case in {"timeout", "cancelled"}:
            raise exception(PRIVATE)
        if case == "transport_error":
            return httpx.Response(503, text=PRIVATE)
        if case == "invalid_response":
            return httpx.Response(200, text=PRIVATE)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"content": PRIVATE})}}]})

    vlm = HostedVLM(Settings(vlm_base_url="https://provider.invalid", vlm_key=PRIVATE), object(),
                    httpx.MockTransport(provider))

    async def complete():
        return await vlm._complete({"private": PRIVATE}, deadline=asyncio.get_running_loop().time() + 2)

    if exception:
        with pytest.raises(exception):
            asyncio.run(complete())
    else:
        assert asyncio.run(complete()) == {"content": PRIVATE}
    assert len(events) == 1
    assert set(events[0]) == {"event", "duration_seconds", "outcome"}
    assert events[0]["event"] == "vlm_provider_completed" and events[0]["outcome"] == case
    assert events[0]["duration_seconds"] >= 0
    assert PRIVATE not in json.dumps(events)
