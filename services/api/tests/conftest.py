import pytest

from pixelrag_api.config import Settings


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        database_url="postgresql://test:test@localhost/test",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="test-only-server-key",
        supabase_jwt_issuer="https://example.supabase.co/auth/v1",
        supabase_jwks_url="https://example.supabase.co/auth/v1/.well-known/jwks.json",
        ai_service_url="http://ai:8001",
        ai_service_token="test-only-internal-token-12345678901234567890",
    )
