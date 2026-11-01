"""Storage credential compatibility; all keys and HTTP responses are fixtures."""
from contextlib import contextmanager

import httpx
import pytest

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.models import StorageRef
from pixelrag_ai.storage import SupabaseObjectStore


@pytest.mark.parametrize("secret", ["sb_secret_fixture-server-key", "fixture-legacy-service-role-jwt"])
def test_storage_reads_and_writes_use_key_appropriate_headers(secret, monkeypatch):
    store = SupabaseObjectStore(Settings(supabase_url="https://project.supabase.co", supabase_key=secret))
    ref = StorageRef(bucket="documents", key="owner/document/original.pdf")
    calls = []

    @contextmanager
    def stream(method, url, **kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        calls.append((method, kwargs["headers"]))
        yield httpx.Response(200, content=b"%PDF-fixture", request=httpx.Request(method, url))

    def post(url, **kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        calls.append(("POST", kwargs["headers"]))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(httpx, "post", post)
    assert store.get(ref, 100) == b"%PDF-fixture"
    store.put(ref, b"%PDF-fixture", "application/pdf")
    assert [method for method, _ in calls] == ["GET", "POST"]
    for _, headers in calls:
        assert headers["apikey"] == secret
        if secret.startswith("sb_secret_"):
            assert "Authorization" not in headers
        else:
            assert headers["Authorization"] == f"Bearer {secret}"


def test_secret_env_alias_precedence_and_legacy_fallback(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "fixture-legacy-service-role-jwt")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_fixture-server-key")
    assert Settings.from_env().supabase_key == "sb_secret_fixture-server-key"
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "")
    assert Settings.from_env().supabase_key == "fixture-legacy-service-role-jwt"


@pytest.mark.parametrize("key", ["", "REPLACE_WITH_SERVER_KEY", "sb_publishable_fixture-public-key"])
def test_missing_or_public_storage_credentials_fail_before_network(key, monkeypatch):
    store = SupabaseObjectStore(Settings(supabase_url="https://project.supabase.co", supabase_key=key))
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: pytest.fail("unauthorized storage request"))
    with pytest.raises(EngineError) as error:
        store.put(StorageRef(bucket="documents", key="owner/document/original.pdf"), b"fixture", "application/pdf")
    assert error.value.code == "configuration_missing"
