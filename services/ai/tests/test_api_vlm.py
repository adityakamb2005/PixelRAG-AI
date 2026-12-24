from dataclasses import replace
import base64
import hashlib
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi.testclient import TestClient
import httpx
import pytest
from pydantic import ValidationError

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.main import create_app
from pixelrag_ai.models import AnswerRequest, HistoryMessage, RetrieveRequest, StorageRef
from pixelrag_ai.vlm import (HostedVLM, SYSTEM_PROMPT, SYSTEM_PROMPT_HISTORY, SYSTEM_PROMPT_SHA256,
                            SYSTEM_PROMPT_V1, SYSTEM_PROMPT_V2, SYSTEM_PROMPT_VERSION)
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


def test_private_http_roundtrip_preserves_json_source_identity_with_upgraded_stack(setup_engine):
    """Actual HTTP serialization/rendering/FAISS; embedding and VLM are explicit fixtures."""
    engine, _, _, build_request = setup_engine
    settings = replace(engine.settings, vlm_base_url="https://provider.invalid/v1",
                       vlm_key="fixture-key", vlm_model="fixture-vision-model")
    def provider(http_request):
        payload = json.loads(http_request.content)
        source_text = payload["messages"][-1]["content"][1]["text"]
        citation = source_text.split("Citation ID: ", 1)[1].split(";", 1)[0]
        encoded = payload["messages"][-1]["content"][2]["image_url"]["url"]
        assert base64.b64decode(encoded.split(",", 1)[1]).startswith(b"\x89PNG")
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"content": "HTTP compatibility fixture; no model inference.",
                                   "answer_status": "grounded", "citation_ids": [citation]})}}]})
    client = TestClient(create_app(engine.settings, engine, HostedVLM(settings, engine, httpx.MockTransport(provider))))
    headers = {"Authorization": f"Bearer {engine.settings.service_token}"}
    built = client.post("/internal/v1/indexes/build", headers=headers, json=build_request.model_dump(mode="json"))
    assert built.status_code == 200
    hits = client.post("/internal/v1/retrieve", headers=headers, json={
        "owner_id": str(OWNER), "indexes": [built.json()["index"]], "query": "fixture mechanics", "top_k": 1})
    assert hits.status_code == 200
    source = hits.json()["hits"][0]
    assert source["document_id"] == str(build_request.document_id)
    assert source["index_version"] == str(build_request.index_version)
    assert source["page_id"] == built.json()["pages"][0]["id"] and source["page_number"] == 1
    assert source["image"] == built.json()["pages"][0]["image"]
    answered = client.post("/internal/v1/answers", headers=headers, json={"owner_id": str(OWNER),
        "question": "Describe the fixture", "sources": [source], "history": []})
    assert answered.status_code == 200 and answered.json()["citation_ids"] == [source["id"]]
    for response in (built, hits, answered):
        assert response.headers["content-type"] == "application/json"
        assert response.headers.get("content-encoding", "identity") == "identity"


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


@pytest.mark.parametrize("base", ["https://provider.invalid/v1", "https://generativelanguage.googleapis.com/v1beta/openai/"])
def test_mock_provider_receives_actual_rendered_image_and_validates_citation(setup_engine, base):
    engine, request, settings = answer_fixture(setup_engine)
    settings = replace(settings, vlm_base_url=base)
    def provider(http_request):
        assert str(http_request.url) == base.rstrip("/") + "/chat/completions"
        assert http_request.headers["Authorization"] == "Bearer fixture-key"
        payload = json.loads(http_request.content)
        assert payload["response_format"] == {"type": "json_object"}
        assert str(request.sources[0].id) in payload["messages"][-1]["content"][1]["text"]
        image_url = payload["messages"][-1]["content"][2]["image_url"]["url"]
        assert base64.b64decode(image_url.split(",", 1)[1]).startswith(b"\x89PNG")
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"content": "Fixture provider response, not live inference.", "answer_status": "grounded", "citation_ids": [str(request.sources[0].id)]})}}]})
    answer = HostedVLM(settings, engine, httpx.MockTransport(provider)).answer(request)
    assert answer.citation_ids == [request.sources[0].id]


def test_prompt_preserves_authentic_v1_evidence_and_versions_new_grounding_instructions():
    assert hashlib.sha256(SYSTEM_PROMPT_V1.encode("utf-8")).hexdigest() == "a41305e4c9ab0ebb6161e529e70bcc04e24a8f44a6ecf1251b2b2a96b7821e65"
    assert hashlib.sha256(SYSTEM_PROMPT_V2.encode("utf-8")).hexdigest() == "0b9bd0c613658154573e77e0d38d95a99d2c992fb384f635e03f7443ecc4c88d"
    assert SYSTEM_PROMPT_VERSION == "visual-grounding-v3"
    assert SYSTEM_PROMPT != SYSTEM_PROMPT_V1
    assert SYSTEM_PROMPT_SHA256 == hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    assert SYSTEM_PROMPT_HISTORY[SYSTEM_PROMPT_VERSION] == SYSTEM_PROMPT_SHA256


@pytest.mark.parametrize("citation", [uuid4(), uuid5(NAMESPACE_URL, "fixture-live-authorized-source")])
def test_mock_qwen_openai_response_uses_live_allowed_source_regardless_of_uuid_version(setup_engine, citation):
    """Protocol fixture only: no Qwen server or generation is executed."""
    engine, request, settings = answer_fixture(setup_engine)
    request = request.model_copy(update={"sources": [request.sources[0].model_copy(update={"id": citation})]})
    settings = replace(settings, vlm_model="Qwen/Qwen3-VL-2B-Instruct")
    def provider(http_request):
        payload = json.loads(http_request.content)
        assert payload["model"] == "Qwen/Qwen3-VL-2B-Instruct"
        assert payload["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
        assert payload["temperature"] == 0 and payload["response_format"] == {"type": "json_object"}
        return httpx.Response(200, json={
            "id": "chatcmpl-protocol-fixture", "object": "chat.completion", "created": 0,
            "model": payload["model"], "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps({"content": "Protocol fixture; no model inference.",
                "answer_status": "grounded", "citation_ids": [str(citation)]}), "refusal": None}}],
            "usage": {"prompt_tokens": 32, "completion_tokens": 24, "total_tokens": 56},
        })
    answer = HostedVLM(settings, engine, httpx.MockTransport(provider)).answer(request)
    assert answer.model == settings.vlm_model and answer.citation_ids == [citation]


@pytest.mark.parametrize("returned_model", ["match", "wrong", "missing"])
def test_opt_in_4b_profile_requires_exact_served_model(setup_engine, monkeypatch, returned_model):
    root = Path(__file__).resolve().parents[3]
    profile = root / "infrastructure/docker/cloud/qwen3-vl-4b.env.example"
    pin = json.loads((root / "notebooks/vlm-candidate-qwen3-vl-4b.json").read_bytes())
    for line in profile.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            monkeypatch.setenv(*line.split("=", 1))
    assert Settings.from_env().vlm_require_model_match is True
    alias = f"pixelrag-qwen3-vl-4b-{pin['revision']}"
    engine, request, settings = answer_fixture(setup_engine)
    settings = replace(settings, vlm_model=Settings.from_env().vlm_model, vlm_require_model_match=True)
    citation = str(request.sources[0].id)

    def provider(http_request):
        assert str(http_request.url) == "https://provider.invalid/v1/chat/completions"
        payload = json.loads(http_request.content)
        assert payload["model"] == alias and payload["response_format"] == {"type": "json_object"}
        assert payload["temperature"] == 0 and payload["max_tokens"] == 2048
        reply = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps({
            "content": "Synthetic transport response.", "answer_status": "grounded", "citation_ids": [citation],
        })}}]}
        if returned_model != "missing":
            reply["model"] = alias if returned_model == "match" else "another-served-model"
        return httpx.Response(200, json=reply)

    vlm = HostedVLM(settings, engine, httpx.MockTransport(provider))
    if returned_model == "match":
        assert vlm.answer(request).citation_ids == [request.sources[0].id]
    else:
        with pytest.raises(EngineError) as error:
            vlm.answer(request)
        assert error.value.code == "invalid_vlm_response"


def test_hosted_model_match_is_off_by_default_and_rejects_a_misspelled_flag(monkeypatch):
    monkeypatch.delenv("VLM_REQUIRE_MODEL_MATCH", raising=False)
    assert Settings.from_env().vlm_require_model_match is False
    monkeypatch.setenv("VLM_REQUIRE_MODEL_MATCH", "yes")
    with pytest.raises(ValueError, match="VLM_REQUIRE_MODEL_MATCH"):
        Settings.from_env()


@pytest.mark.parametrize("decision", ["pass", "follow_up", "line_break", "changed_boundary", "contradicted", "unclear",
                                      "partial", "foreign", "missing_page", "answers_other_question"])
def test_opt_in_claim_review_checks_coverage_and_cited_visual_observations(setup_engine, decision):
    engine, request, settings = answer_fixture(setup_engine)
    built = engine.build(setup_engine[-1])
    hits = engine.retrieve(RetrieveRequest(owner_id=OWNER, indexes=[built.index], query="fixture", top_k=2)).hits
    request = request.model_copy(update={"sources": hits})
    if decision == "follow_up":
        request = request.model_copy(update={"question": "How is the next one different?", "history": [
            HistoryMessage(role="user", content="Compare the two labels in the diagram."),
            HistoryMessage(role="assistant", content="The first label is at the top."),
        ]})
    first, second = (str(hit.id) for hit in hits)
    cited = [first] if decision in ("foreign", "follow_up") else [first, second]
    draft = {
        "content": "The first diagram has one label. The next diagram shows a different label.",
        "answer_status": "grounded",
        "citation_ids": cited,
    }
    claims = [
        {"quote": "The first diagram has one label.", "verdict": "supported",
         "observations": [{"citation_id": first, "detail": "Example label on the first diagram"}]},
        {"quote": "The next diagram shows a different label.", "verdict": "supported",
         "observations": [{"citation_id": second, "detail": "Different label on the second diagram"}]},
    ]
    if decision in ("contradicted", "unclear"):
        claims[1]["verdict"] = decision
    if decision == "partial":
        claims.pop()
    if decision == "changed_boundary":
        claims[0]["quote"] = "The first diagram has one la bel."
    if decision == "line_break":
        claims[0]["quote"] = "The first diagram\n has one label."
    if decision in ("missing_page", "follow_up"):
        claims[1]["observations"][0]["citation_id"] = first
    review = {"answers_question": decision != "answers_other_question", "claims": claims}
    payloads = []

    def provider(http_request):
        payloads.append(json.loads(http_request.content))
        value = draft if len(payloads) == 1 else review
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                                                     "message": {"content": json.dumps(value)}}]})

    vlm = HostedVLM(replace(settings, vlm_verify_claims=True), engine, httpx.MockTransport(provider))
    if decision in ("partial", "foreign", "changed_boundary"):
        with pytest.raises(EngineError) as error:
            vlm.answer(request)
        assert error.value.code == "invalid_vlm_response"
    else:
        answer = vlm.answer(request)
        if decision in ("pass", "line_break", "follow_up"):
            assert [str(citation) for citation in answer.citation_ids] == cited
            assert answer.content == draft["content"]
        else:
            assert answer.answer_status == "insufficient_evidence" and answer.citation_ids == []
    assert len(payloads) == 2 and len(payloads[1]["messages"]) == 2
    reviewed = payloads[1]["messages"][1]["content"]
    first_source = 2
    if decision == "follow_up":
        policy = payloads[1]["messages"][0]["content"]
        assert "only to resolve references" in policy and "never evidence for a claim" in policy
        assert reviewed[2]["type"] == "text"
        prefix, history = reviewed[2]["text"].split("\n", 1)
        assert prefix == "Prior conversation (context only):"
        assert json.loads(history) == payloads[0]["messages"][1:-1]
        first_source = 3
    assert reviewed[first_source:] == payloads[0]["messages"][-1]["content"][1:1 + len(cited) * 2]


def test_opt_in_claim_review_shares_deadline_and_skips_initial_abstention(setup_engine, monkeypatch):
    engine, request, settings = answer_fixture(setup_engine)
    deadlines = []
    mode = "insufficient_evidence"

    async def provider(_self, _payload, *, deadline):
        deadlines.append(deadline)
        if len(deadlines) == 2:
            raise TimeoutError
        answer = {"content": "Fixture response.", "answer_status": mode,
                  "citation_ids": [str(request.sources[0].id)] if mode == "grounded" else []}
        return json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()

    monkeypatch.setattr(HostedVLM, "_provider_response", provider)
    vlm = HostedVLM(replace(settings, vlm_verify_claims=True), engine)
    assert vlm.answer(request).answer_status == "insufficient_evidence" and len(deadlines) == 1
    deadlines.clear()
    mode = "grounded"
    with pytest.raises(EngineError) as error:
        vlm.answer(request)
    assert error.value.code == "ai_timeout"
    assert len(deadlines) == 2 and deadlines[0] == deadlines[1]


def test_mock_experiment_citation_is_rejected_when_absent_from_live_sources(setup_engine):
    engine, request, settings = answer_fixture(setup_engine)
    experiment_id = uuid5(NAMESPACE_URL, "pixelrag:colab-evaluation:fixture-pdf:page:1")
    assert experiment_id not in {source.id for source in request.sources}
    provider = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": [{
        "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps({
            "content": "Protocol fixture; no model inference.", "answer_status": "grounded",
            "citation_ids": [str(experiment_id)]})}}]}))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response"


@pytest.mark.parametrize("field", ["content", "answer_status", "citation_ids"])
def test_mock_provider_duplicate_answer_keys_are_rejected(setup_engine, field):
    engine, request, settings = answer_fixture(setup_engine)
    fields = {"content": "PRIVATE fixture", "answer_status": "grounded", "citation_ids": [str(request.sources[0].id)]}
    content = "{" + ",".join(json.dumps(key) + ":" + json.dumps(value) for key, value in fields.items())
    content += "," + json.dumps(field) + ":" + json.dumps(fields[field]) + "}"
    provider = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": [{"message": {"content": content}}]}))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response" and "PRIVATE" not in str(error.value)


def test_mock_provider_duplicate_envelope_keys_are_rejected(setup_engine):
    engine, request, settings = answer_fixture(setup_engine)
    choices = [{"message": {"content": json.dumps({"content": "Fixture only.", "answer_status": "grounded",
                                                 "citation_ids": [str(request.sources[0].id)]})}}]
    envelope = '{"choices":[],"choices":' + json.dumps(choices) + "}"
    provider = httpx.MockTransport(lambda _: httpx.Response(200, content=envelope))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response"


@pytest.mark.parametrize("content", [" ", "\t\r\n", "\u2003"])
@pytest.mark.parametrize("status", ["grounded", "insufficient_evidence"])
def test_mock_provider_whitespace_answers_are_rejected(setup_engine, content, status):
    engine, request, settings = answer_fixture(setup_engine)
    provider = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
        "content": content, "answer_status": status,
        "citation_ids": [str(request.sources[0].id)] if status == "grounded" else []})}}]}))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response"


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_mock_provider_nonstandard_json_constants_are_rejected(setup_engine, constant):
    engine, request, settings = answer_fixture(setup_engine)
    # Even otherwise ignored envelope metadata must be valid JSON.
    envelope = json.dumps({"choices": [{"message": {"content": json.dumps({"content": "Fixture only.",
        "answer_status": "grounded", "citation_ids": [str(request.sources[0].id)]})}}]})
    envelope = envelope[:-1] + ',"unused":' + constant + "}"
    provider = httpx.MockTransport(lambda _: httpx.Response(200, content=envelope))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response"


@pytest.mark.parametrize("base", [
    "http://provider.invalid/v1", "https://", "https://name:PRIVATE@provider.invalid/v1",
    "https://provider.invalid/v1?key=PRIVATE", "https://provider.invalid/v1#PRIVATE",
    "https://provider.invalid:99999/v1", "https://provider.invalid\\other/v1",
    "https://provider.invalid/v1\n",
])
def test_invalid_provider_endpoint_fails_before_reading_or_transmitting_images(setup_engine, base, monkeypatch):
    engine, request, settings = answer_fixture(setup_engine)
    monkeypatch.setattr(engine, "source_bytes", lambda *a: pytest.fail("Images must not be read for an invalid endpoint"))
    with pytest.raises(EngineError) as error:
        HostedVLM(replace(settings, vlm_base_url=base), engine).answer(request)
    assert error.value.code == "vlm_not_configured" and "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("reason", ["length", "content_filter", "tool_calls", "refusal"])
def test_mock_incomplete_generation_is_rejected_even_when_content_is_valid_json(setup_engine, reason):
    engine, request, settings = answer_fixture(setup_engine)
    content = json.dumps({"content": "Incomplete fixture, not an AI answer.", "answer_status": "grounded",
                          "citation_ids": [str(request.sources[0].id)]})
    message = {"content": content}
    if reason == "refusal":
        message["refusal"] = "PRIVATE fixture refusal"
    provider = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": [
        {"finish_reason": "stop" if reason == "refusal" else reason, "message": message}]}))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response"


@pytest.mark.parametrize("defect", ["multiple_choices", "tool_call", "function_call", "wrong_role", "provider_model_field"])
def test_mock_provider_does_not_silently_accept_ambiguous_or_changed_answer_contract(setup_engine, defect):
    engine, request, settings = answer_fixture(setup_engine)
    answer = {"content": "Fixture only.", "answer_status": "grounded", "citation_ids": [str(request.sources[0].id)]}
    message = {"role": "assistant"}
    if defect == "tool_call":
        message["tool_calls"] = [{"id": "unused"}]
    elif defect == "function_call":
        message["function_call"] = {"name": "unused"}
    elif defect == "wrong_role":
        message["role"] = "user"
    elif defect == "provider_model_field":
        answer["model"] = "provider-added"
    message["content"] = json.dumps(answer)
    choices = [{"finish_reason": "stop", "message": message}]
    if defect == "multiple_choices":
        choices.append({"finish_reason": "stop", "message": message})
    provider = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": choices}))
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, provider).answer(request)
    assert error.value.code == "invalid_vlm_response"


def test_mock_provider_redirect_does_not_forward_key_or_images(setup_engine):
    engine, request, settings = answer_fixture(setup_engine)
    calls = []
    def provider(http_request):
        calls.append(str(http_request.url))
        return httpx.Response(307, headers={"Location": "https://other.invalid/collect"})
    with pytest.raises(EngineError) as error:
        HostedVLM(settings, engine, httpx.MockTransport(provider)).answer(request)
    assert error.value.code == "ai_unavailable"
    assert calls == ["https://provider.invalid/v1/chat/completions"]


def test_provider_client_ignores_implicit_proxy_environment(setup_engine, monkeypatch):
    engine, request, settings = answer_fixture(setup_engine)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://proxy.invalid:3128")
    monkeypatch.setenv("NO_PROXY", "")
    actual_client, clients = httpx.AsyncClient, []
    def capture_client(*args, **kwargs):
        def provider(request):
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
                "content": "Fixture only.", "answer_status": "insufficient_evidence", "citation_ids": []})}}]})
        kwargs["transport"] = httpx.MockTransport(provider)
        client = actual_client(*args, **kwargs)
        clients.append(client)
        return client
    monkeypatch.setattr(httpx, "AsyncClient", capture_client)
    HostedVLM(settings, engine).answer(request)
    assert len(clients) == 1 and clients[0].trust_env is False
    assert clients[0]._mounts == {} and clients[0].is_closed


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
