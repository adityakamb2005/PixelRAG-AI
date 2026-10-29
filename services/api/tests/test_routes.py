from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
import pytest

from pixelrag_api.errors import APIError, missing
from pixelrag_api.main import OwnerRateLimit, create_app


@asynccontextmanager
async def client_for(settings, **overrides):
    owner = uuid4()
    resources = {
        "config": settings,
        "repo": AsyncMock(),
        "storage": AsyncMock(),
        "ai": AsyncMock(),
        "auth": AsyncMock(),
        "rate": OwnerRateLimit(1000),
        **overrides,
    }
    resources["auth"].verify.return_value = owner
    app = create_app(settings, resources)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer test-only-token"},
        ) as client:
            yield client, resources, owner


async def test_health_and_auth_fail_closed(settings):
    async with client_for(settings) as (client, r, owner):
        assert (await client.get("/healthz")).json() == {"status": "ok"}
        response = await client.get("/v1/documents", headers={"Authorization": ""})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthenticated"
        r["repo"].list_rows.assert_not_called()
        assert (await client.get("/internal/v1/retrieve")).status_code == 404


async def test_cors_uses_dotenv_startup_settings_and_rejects_other_origins(settings, monkeypatch, tmp_path):
    import pixelrag_api.main as main
    from pixelrag_api.config import Settings

    env_file = tmp_path / ".env"
    env_file.write_text("CORS_ORIGINS=https://web.pixelrag.test\n", encoding="utf-8")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    configured = Settings(_env_file=env_file, **settings.model_dump(exclude={"cors_origins"}))
    monkeypatch.setattr(main, "Settings", lambda: configured)
    app = create_app(resources={"config": configured})
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = {
                "Origin": "https://web.pixelrag.test",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization,Idempotency-Key,Content-Type",
            }
            response = await client.options("/v1/documents", headers=headers)
            assert response.status_code == 200
            assert response.headers["access-control-allow-origin"] == headers["Origin"]
            response = await client.options("/v1/documents", headers=headers | {"Origin": "https://attacker.invalid"})
            assert response.status_code == 400
            assert "access-control-allow-origin" not in response.headers
            response = await client.get("/v1/documents", headers={"Origin": headers["Origin"]})
            assert response.status_code == 401
            assert response.headers["access-control-allow-origin"] == headers["Origin"]


@pytest.mark.parametrize(
    "error,status,code",
    [
        (asyncpg.ConnectionDoesNotExistError("private database detail"), 503, "database_unavailable"),
        (asyncpg.InternalServerError("too many authentication failures, new connections are temporarily blocked"), 503, "database_unavailable"),
        (asyncpg.InvalidPasswordError("private database detail"), 503, "database_unavailable"),
        (asyncpg.UndefinedTableError("private database detail"), 500, "internal_error"),
    ],
)
async def test_database_errors_are_redacted_and_keep_cors(settings, error, status, code):
    async with client_for(settings) as (client, resources, owner):
        resources["repo"].list_rows.side_effect = error
        response = await client.get("/v1/documents", headers={"Origin": "http://localhost:3000"})
        assert response.status_code == status
        assert response.json()["error"]["code"] == code
        assert response.json()["error"]["retryable"] is True
        assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
        assert (response.headers.get("retry-after") == "60") is (status == 503)
        assert "private database detail" not in response.text
        assert "authentication failures" not in response.text
        denied = await client.get("/v1/documents", headers={"Authorization": "", "Origin": "http://localhost:3000"})
        assert denied.status_code == 401


async def test_validation_errors_do_not_echo_payload_and_owner_is_verified(settings):
    async with client_for(settings) as (client, r, owner):
        response = await client.post(
            "/v1/conversations",
            json={"document_ids": [str(uuid4())], "owner_id": "secret"},
        )
        assert response.status_code == 422
        assert "secret" not in response.text
        assert (await client.get("/v1/documents?limit=101")).status_code == 422
        r["repo"].list_rows.return_value = {"items": [], "next_cursor": None}
        assert (await client.get("/v1/documents")).status_code == 200
        r["repo"].list_rows.assert_awaited_with(owner, "documents", None, 50)


async def test_upload_mime_magic_limits_and_idempotent_replay(settings):
    async with client_for(settings) as (client, r, owner):
        header = {"Idempotency-Key": str(uuid4())}
        for content, mime in [
            (b"%PDF-test", "text/plain"),
            (b"not-pdf", "application/pdf"),
        ]:
            response = await client.post(
                "/v1/documents",
                headers=header,
                files={"file": ("file.pdf", content, mime)},
            )
            assert response.status_code == 415
        r["repo"].reserve.assert_not_called()
        settings.max_upload_bytes = 20
        response = await client.post(
            "/v1/documents",
            headers=header,
            files={"file": ("f.pdf", b"%PDF-" + b"a" * 21, "application/pdf")},
        )
        assert response.status_code == 413
        r["storage"].upload.assert_not_called()
        now = datetime.now(timezone.utc).isoformat()
        response_body = {
            "document": {
                "id": str(uuid4()),
                "title": "file",
                "filename": "f.pdf",
                "status": "queued",
                "page_count": None,
                "created_at": now,
                "updated_at": now,
                "error_code": None,
            },
            "job": {
                "id": str(uuid4()),
                "document_id": str(uuid4()),
                "kind": "ingest",
                "status": "queued",
                "attempt": 0,
                "created_at": now,
                "updated_at": now,
                "error_code": None,
            },
        }
        r["repo"].reserve.return_value = response_body
        response = await client.post(
            "/v1/documents",
            headers=header,
            files={"file": ("f.pdf", b"%PDF-test", "application/pdf")},
        )
        assert response.status_code == 202
        r["storage"].upload.assert_not_called()


async def test_sources_reauthorize_before_signing_and_never_cache(settings):
    async with client_for(settings) as (client, r, owner):
        document, page = uuid4(), uuid4()
        r["repo"].sign_asset.side_effect = missing()
        response = await client.get(f"/v1/documents/{document}/pages/{page}/image")
        assert response.status_code == 404
        r["storage"].sign.assert_not_called()
        r["repo"].sign_asset.side_effect = None
        r["repo"].sign_asset.return_value = {
            "url": "https://example.invalid/test-only-signed",
            "expires_at": datetime.now(timezone.utc),
            "content_type": "application/pdf",
        }
        response = await client.get(f"/v1/documents/{document}/content")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        r["repo"].sign_asset.assert_awaited_with(owner, document, None, r["storage"])


async def test_failed_generation_is_persisted_and_error_is_safe(settings):
    async with client_for(settings) as (client, r, owner):
        r["repo"].reserve.return_value = None
        r["repo"].start_turn.return_value = (
            [
                {
                    "document_id": str(uuid4()),
                    "index_version": str(uuid4()),
                    "pipeline_fingerprint": "test",
                }
            ],
            [],
        )
        r["ai"].call.side_effect = APIError(504, "ai_timeout", "Timed out.", True)
        response = await client.post(
            f"/v1/conversations/{uuid4()}/messages",
            headers={"Idempotency-Key": str(uuid4())},
            json={"content": "Question"},
        )
        assert response.status_code == 504
        r["repo"].fail_turn.assert_awaited_once()
        r["repo"].complete_turn.assert_not_called()


async def test_body_limit_counts_chunked_bytes_before_parsing(settings):
    settings.max_upload_bytes = 10
    async with client_for(settings) as (client, r, owner):

        async def chunks():
            yield b'--test\r\nContent-Disposition: form-data; name="file"; filename="f.pdf"\r\nContent-Type: application/pdf\r\n\r\n%PDF-'
            yield b"x" * 40000
            yield b"x" * 40000
            yield b"\r\n--test--\r\n"

        response = await client.post(
            "/v1/documents",
            content=chunks(),
            headers={
                "Content-Type": "multipart/form-data; boundary=test",
                "Idempotency-Key": str(uuid4()),
            },
        )
        assert response.status_code == 413


def test_public_operations_exactly_match_canonical_list(settings):
    app = create_app(settings)
    actual = {
        route.operation_id
        for route in app.routes
        if getattr(route, "operation_id", None)
    }
    assert actual == {
        "getHealth",
        "listDocuments",
        "uploadDocument",
        "getDocument",
        "renameDocument",
        "deleteDocument",
        "retryDocument",
        "getLatestDocumentJob",
        "listDocumentPages",
        "getDocumentContent",
        "getPageImage",
        "listConversations",
        "createConversation",
        "getConversation",
        "renameConversation",
        "deleteConversation",
        "listMessages",
        "askQuestion",
    }
