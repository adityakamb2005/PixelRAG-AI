import pytest
from pydantic import ValidationError

from pixelrag_api.config import Settings


def test_invalid_startup_config_redacts_raw_secrets(settings):
    values = settings.model_dump()
    secrets = {
        "database_url": "postgresql://test:DO_NOT_LOG_DATABASE_SECRET@localhost/test",
        "supabase_service_role_key": "DO_NOT_LOG_SERVICE_ROLE_SECRET",
        "ai_service_token": "DO_NOT_LOG_PRIVATE_AI_SECRET_12345678901234567890",
    }
    values.update(secrets)
    # Model-level failure historically includes the complete raw input dictionary.
    values["supabase_jwt_issuer"] = "https://different-project.invalid/auth/v1"
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **values)
    for secret in secrets.values():
        assert secret not in str(error.value)
    assert "input_value" not in str(error.value)


@pytest.mark.parametrize("timeout", [59, 3601])
def test_build_timeout_matches_private_ai_bounds(settings, timeout):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            **(settings.model_dump() | {"ai_build_timeout_seconds": timeout}),
        )


def test_supabase_secret_key_environment_alias(settings, monkeypatch):
    values = settings.model_dump(exclude={"supabase_service_role_key"})
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test-only-server-credential")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "legacy-test-only")
    configured = Settings(_env_file=None, **values)
    assert configured.supabase_service_role_key.get_secret_value() == (
        "sb_secret_test-only-server-credential"
    )
    monkeypatch.delenv("SUPABASE_SECRET_KEY")
    assert Settings(_env_file=None, **values).supabase_service_role_key.get_secret_value() == (
        "legacy-test-only"
    )


def test_supabase_publishable_key_is_not_a_server_credential(settings):
    with pytest.raises(ValidationError, match="server-only"):
        Settings(
            _env_file=None,
            **(settings.model_dump() | {"supabase_service_role_key": "sb_publishable_test-only"}),
        )


def test_database_password_requires_escaped_credential_delimiter(settings):
    values = settings.model_dump()
    with pytest.raises(ValidationError, match="Percent-encode") as error:
        Settings(_env_file=None, **(values | {"database_url": "postgresql://test:private@password@localhost/test"}))
    assert "private@password" not in str(error.value)
    configured = Settings(_env_file=None, **(values | {"database_url": "postgresql://test:private%40password@localhost/test"}))
    assert configured.database_url.get_secret_value().endswith("private%40password@localhost/test")
