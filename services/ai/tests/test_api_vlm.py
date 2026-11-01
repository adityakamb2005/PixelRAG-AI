from dataclasses import replace
import base64
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
import pytest
from pydantic import ValidationError

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.main import create_app
from pixelrag_ai.models import AnswerRequest, RetrieveRequest, StorageRef
from pixelrag_ai.vlm import HostedVLM
from test_engine import OWNER, setup_engine


def test_private_routes_reject_browser_or_missing_credentials(setup_engine):
    engine, store, embedder, request = setup_engine
    client = TestClient(create_app(engine.settings, engine))
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.post("/internal/v1/indexes/build", json=request.model_dump(mode="json")).status_code == 401
    assert client.post("/internal/v1/indexes/build", headers={"Authorization": "Bearer unrelated-user-jwt"}, json=request.model_dump(mode="json")).status_code == 401
    assert client.get("/openapi.json").status_code == 404
    response = client.post("/internal/v1/indexes/build", headers={"Authorization": f"Bearer {engine.settings.service_token}"}, json=request.model_dump(mode="json"))
    assert response.status_code == 200
    assert response.json()["pages"][0]["page_number"] == 1


def test_missing_service_auth_config_fails_closed():
    client = TestClient(create_app(Settings()))
    response = client.post("/internal/v1/answers", json={})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "configuration_missing"


def test_validation_errors_are_safe_contract_envelopes(setup_engine):
    engine, *_ = setup_engine
    client = TestClient(create_app(engine.settings, engine))
    response = client.post("/internal/v1/retrieve", headers={"Authorization": f"Bearer {engine.settings.service_token}"}, json={"owner_id": "PRIVATE-INVALID-VALUE"})
    assert response.status_code == 422
    assert "PRIVATE-INVALID-VALUE" not in response.text
    assert set(response.json()["error"]) == {"code", "message", "request_id", "retryable"}


@pytest.mark.parametrize("key", ["../secret", "/absolute", "a/../b", "a\\b", "https://evil/path", "a/%2e%2e/b", "a//b"])
def test_storage_path_traversal_and_urls_rejected(key):
    with pytest.raises(ValidationError):
        StorageRef(bucket="documents", key=key)


def answer_fixture(setup_engine):
    engine, store, embedder, build_request = setup_engine
    built = engine.build(build_request)
    hit = engine.retrieve(RetrieveRequest(owner_id=OWNER, indexes=[built.index], query="fixture mechanics", top_k=1)).hits[0]
    request = AnswerRequest(owner_id=OWNER, question="Describe the fixture", sources=[hit], history=[])
    settings = replace(engine.settings, vlm_base_url="https://provider.invalid/v1", vlm_key="fixture-key", vlm_model="fixture-vision-model")
    return engine, request, settings


def test_mock_provider_receives_actual_rendered_image_and_validates_citation(setup_engine):
    engine, request, settings = answer_fixture(setup_engine)
    def provider(http_request):
        payload = json.loads(http_request.content)
        assert str(request.sources[0].id) in payload["messages"][-1]["content"][1]["text"]
        image_url = payload["messages"][-1]["content"][2]["image_url"]["url"]
        assert base64.b64decode(image_url.split(",", 1)[1]).startswith(b"\x89PNG")
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"content": "Fixture provider response, not live inference.", "answer_status": "grounded", "citation_ids": [str(request.sources[0].id)]})}}]})
    answer = HostedVLM(settings, engine, httpx.MockTransport(provider)).answer(request)
    assert answer.citation_ids == [request.sources[0].id]


def test_mock_provider_invented_citation_rejected(setup_engine):
    engine, request, settings = answer_fixture(setup_engine)
    provider = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"content": "Bad fixture", "answer_status": "grounded", "citation_ids": [str(uuid4())]})}}]}))
    with pytest.raises(EngineError, match="valid grounded citations"):
        HostedVLM(settings, engine, provider).answer(request)


@pytest.mark.parametrize("envelope", [
    {"choices": []},  # Providers may filter output without returning a first choice.
    {"choices": [{"message": {"content": None}}]},
    {"choices": [{"message": {"content": "PRIVATE malformed fixture content"}}]},
    {"choices": [{"message": {}}]},
])
def test_mock_provider_malformed_or_filtered_output_has_safe_error(setup_engine, envelope):
    engine, request, settings = answer_fixture(setup_engine)
    provider = httpx.MockTransport(lambda _: httpx.Response(200, json=envelope))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response"
    assert "PRIVATE" not in str(error.value)


def test_no_evidence_abstains_without_provider_call(setup_engine):
    engine, *_ = setup_engine
    answer = HostedVLM(engine.settings, engine).answer(AnswerRequest(owner_id=OWNER, question="Unknown content?", sources=[], history=[]))
    assert answer.answer_status == "insufficient_evidence"
    assert not answer.citation_ids


def test_nonempty_sources_require_configured_provider(setup_engine):
    engine, request, settings = answer_fixture(setup_engine)
    with pytest.raises(EngineError, match="not configured"):
        HostedVLM(engine.settings, engine).answer(request)


def test_mock_provider_timeout_safe_error(setup_engine):
    engine, request, settings = answer_fixture(setup_engine)
    def provider(_):
        raise httpx.ReadTimeout("PRIVATE provider details")
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, httpx.MockTransport(provider)).answer(request)
    assert error.value.status == 504
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("kwargs", [{"service_token": "too-short"}, {"build_timeout": 0}, {"build_timeout": 3601}, {"render_timeout": -1}, {"vlm_timeout": 0}, {"max_page_pixels": 40_000_001}, {"max_render_bytes": 0}, {"max_pages": 0}])
def test_invalid_runtime_limits_fail_configuration(kwargs):
    with pytest.raises(ValueError):
        Settings(**kwargs)
