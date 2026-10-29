from urllib.parse import urlparse

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    database_url: SecretStr
    supabase_url: str
    supabase_service_role_key: SecretStr = Field(
        validation_alias=AliasChoices(
            "SUPABASE_SECRET_KEY",
            "SUPABASE_SERVICE_ROLE_KEY",
            "supabase_service_role_key",
        )
    )
    supabase_jwt_issuer: str
    supabase_jwt_audience: str = "authenticated"
    supabase_jwks_url: str
    ai_service_url: str
    ai_service_token: SecretStr
    cors_origins: str = "http://localhost:3000"
    signed_url_ttl_seconds: int = Field(300, ge=1, le=300)
    max_upload_bytes: int = Field(52428800, ge=1, le=52428800)
    job_lease_seconds: int = Field(300, ge=30, le=3600)
    job_max_attempts: int = Field(3, ge=1, le=3)
    ai_build_timeout_seconds: int = Field(3600, ge=60, le=3600)
    owner_storage_quota_bytes: int = Field(1073741824, ge=52428800)
    requests_per_minute: int = Field(120, ge=1, le=10000)

    @model_validator(mode="after")
    def secure(self) -> "Settings":
        for name in ("database_url", "supabase_service_role_key", "ai_service_token"):
            value = getattr(self, name).get_secret_value()
            if not value or "REPLACE" in value or "YOUR_" in value:
                raise ValueError(f"Configure {name}")
        if len(self.ai_service_token.get_secret_value()) < 32:
            raise ValueError("AI service token must contain at least 32 characters")
        if urlparse(self.database_url.get_secret_value()).netloc.count("@") > 1:
            raise ValueError("Percent-encode reserved characters in DATABASE_URL credentials")
        if self.supabase_service_role_key.get_secret_value().startswith("sb_publishable_"):
            raise ValueError("Storage requires a server-only Supabase secret key")
        origin = self.supabase_url.rstrip("/")
        parsed = urlparse(origin)
        if parsed.scheme != "https" and parsed.hostname not in (
            "localhost",
            "127.0.0.1",
            "kong",
        ):
            raise ValueError("Supabase requires HTTPS outside local development")
        if parsed.username or parsed.password or "YOUR_" in origin:
            raise ValueError("Invalid Supabase URL")
        if self.supabase_jwt_issuer.rstrip("/") != origin + "/auth/v1":
            raise ValueError("JWT issuer must match Supabase project")
        if self.supabase_jwks_url != origin + "/auth/v1/.well-known/jwks.json":
            raise ValueError("JWKS must match configured Supabase project")
        if "*" in self.cors_origins:
            raise ValueError("Explicit CORS origins are required")
        return self
