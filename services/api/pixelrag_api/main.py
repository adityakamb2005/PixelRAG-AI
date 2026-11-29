import asyncio
import hashlib
import logging
import time
from contextlib import asynccontextmanager
from tempfile import SpooledTemporaryFile
from typing import Annotated, Callable
from uuid import UUID, uuid4

import asyncpg
import httpx
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .auth import JWTVerifier
from .config import Settings
from .errors import APIError, conflict
from .failure_boundary import APIFailureBoundary, origin_is_allowed
from .gateways import AI, Storage
from .models import (
    Accepted,
    Conversation,
    ConversationInput,
    ConversationList,
    Document,
    DocumentList,
    Job,
    MessageList,
    PageList,
    Question,
    SignedAsset,
    TitleInput,
    Turn,
)
from .repository import Repository, digest

logger = logging.getLogger("pixelrag_api")


class RuntimeCORSMiddleware(CORSMiddleware):
    """Use validated startup settings, including origins loaded from .env."""

    def __init__(self, app, settings: Callable[[], Settings], **kwargs):
        super().__init__(app, **kwargs)
        self.settings = settings

    def is_allowed_origin(self, origin: str) -> bool:
        return origin_is_allowed(origin, self.settings().cors_origins)


class BodyLimit:
    """Count bytes before multipart/JSON parsing, including chunked requests."""

    def __init__(self, app, limit: int | Callable[[], int]):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        is_upload = scope["path"] == "/v1/documents" and scope["method"] == "POST"
        limit = self.limit() if is_upload and callable(self.limit) else self.limit
        maximum = limit + 65536 if is_upload else 131072
        declared = next((value.decode("latin-1") for key, value in scope["headers"]
                         if key.lower() == b"content-length"), None)
        if declared is not None and declared.isdecimal() and (
            len(declared) > 20 or int(declared) > maximum
        ):
            error = APIError(413, "upload_too_large", "Request exceeds the size limit.")
            return await JSONResponse(error.body(), status_code=413)(scope, receive, send)
        total = 0
        exceeded = False
        replaced = False

        async def bounded():
            nonlocal total, exceeded
            event = await receive()
            total += len(event.get("body", b""))
            if total > maximum:
                exceeded = True
                raise APIError(
                    413, "upload_too_large", "Request exceeds the size limit."
                )
            return event

        async def guarded_send(message):
            nonlocal replaced
            if exceeded:
                if not replaced:
                    replaced = True
                    error = APIError(
                        413, "upload_too_large", "Request exceeds the size limit."
                    )
                    await JSONResponse(error.body(), status_code=413)(
                        scope, receive, send
                    )
                return
            await send(message)

        try:
            await self.app(scope, bounded, guarded_send)
        except APIError as error:
            if not replaced:
                await JSONResponse(error.body(), status_code=error.status)(
                    scope, receive, send
                )


class OwnerRateLimit:
    """Bounded per-process rate limiter; shared ingress limits are required on scale-out."""

    def __init__(self, maximum: int):
        self.maximum = maximum
        self.windows: dict[UUID, tuple[float, int]] = {}

    def check(self, owner: UUID):
        now = time.monotonic()
        if owner not in self.windows and len(self.windows) >= 10000:
            self.windows = {
                key: entry for key, entry in self.windows.items() if now - entry[0] < 60
            }
            if len(self.windows) >= 10000:
                raise APIError(429, "rate_limited", "Request limit reached; retry shortly.", True)
        stamp, count = self.windows.get(owner, (now, 0))
        if now - stamp >= 60:
            stamp, count = now, 0
        if count >= self.maximum:
            raise APIError(
                429, "rate_limited", "Request limit reached; retry shortly.", True
            )
        self.windows[owner] = stamp, count + 1


def create_app(settings: Settings | None = None, resources=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        if resources is not None:
            app.state.resources = resources
            yield
            return
        pool = None
        phase = "startup"
        cancellation = None
        try:
            config = settings or Settings()
            pool = await asyncpg.create_pool(
                config.database_url.get_secret_value(),
                min_size=1,
                max_size=10,
                command_timeout=30,
            )
            async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
                app.state.resources = {
                    "config": config,
                    "repo": Repository(
                        pool, config.ai_build_timeout_seconds, config.job_max_attempts
                    ),
                    "storage": Storage(config, client),
                    "ai": AI(config, client),
                    "auth": JWTVerifier(config, client),
                    "rate": OwnerRateLimit(config.requests_per_minute),
                }
                phase = "shutdown"
                try:
                    yield
                except asyncio.CancelledError as error:
                    # Keep cancellation authoritative if HTTP cleanup also fails.
                    cancellation = error
                    raise
        except asyncio.CancelledError as error:
            cancellation = error
            raise
        except Exception:
            if cancellation is not None:
                raise cancellation from None
            logger.error(phase + "_failed", extra={"safe_code": phase.upper() + "_FAILED"})
            raise RuntimeError("API " + phase + " failed.") from None
        finally:
            if pool is not None:
                try:
                    await pool.close()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.error("lifecycle_cleanup_failed", extra={"safe_code": "CLEANUP_FAILED"})
                    if cancellation is None:
                        raise RuntimeError("API lifecycle cleanup failed.") from None

    api = FastAPI(title="PixelRAG AI", version="0.2.0", lifespan=lifespan)
    # Config is loaded during startup to fail closed without contacting dependencies at import.
    api.add_middleware(
        BodyLimit, limit=lambda: api.state.resources["config"].max_upload_bytes
    )
    api.add_middleware(
        RuntimeCORSMiddleware,
        settings=lambda: api.state.resources["config"],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["Retry-After"],
    )
    api.add_middleware(
        APIFailureBoundary,
        allowed_origin=lambda origin: origin_is_allowed(origin, api.state.resources["config"].cors_origins),
    )
    @api.exception_handler(APIError)
    async def api_error(request, error):
        headers = {"Retry-After": "60"} if error.status in {429, 503} else {}
        if error.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse(error.body(), status_code=error.status, headers=headers)

    @api.exception_handler(RequestValidationError)
    async def validation(request, error):
        return JSONResponse(
            APIError(422, "validation_error", "Request fields are invalid.").body(),
            status_code=422,
        )

    @api.exception_handler(HTTPException)
    async def http_error(request, error):
        status = error.status_code
        return JSONResponse(
            APIError(
                status,
                "not_found" if status == 404 else "invalid_request",
                "Request could not be processed.",
            ).body(),
            status_code=status,
        )

    @api.exception_handler(asyncpg.PostgresError)
    async def database_error(request: Request, error: asyncpg.PostgresError) -> JSONResponse:
        # Pooler authentication circuit breakers can use XX000 instead of a
        # connection-class SQLSTATE. Never return or log their raw messages.
        state = error.sqlstate or ""
        if state == "PR001":
            return JSONResponse(conflict("Account writes are unavailable.").body(), status_code=409)
        unavailable = state[:2] in {"08", "53", "28"} or state == "57P03"
        if state == "XX000":
            unavailable = any(
                marker in str(error).lower()
                for marker in ("temporarily blocked", "circuit breaker")
            )
        status = 503 if unavailable else 500
        code = "database_unavailable" if unavailable else "internal_error"
        logger.error("database_request_failed", extra={"safe_code": code.upper()})
        return JSONResponse(
            APIError(
                status,
                code,
                "The database is temporarily unavailable. Try again shortly."
                if unavailable
                else "The request could not be completed.",
                True,
            ).body(),
            status_code=status,
            headers={"Retry-After": "60"} if unavailable else {},
        )

    @api.exception_handler(Exception)
    async def internal(request, error):
        logger.error("request_failed", extra={"safe_code": "INTERNAL_ERROR"})
        return JSONResponse(
            APIError(
                500, "internal_error", "The request could not be completed.", True
            ).body(),
            status_code=500,
        )

    async def owned(
        request: Request, authorization: Annotated[str | None, Header()] = None
    ):
        if not authorization or not authorization.startswith("Bearer "):
            raise APIError(401, "unauthenticated", "A valid user session is required.")
        resources = request.app.state.resources
        owner = await resources["auth"].verify(authorization[7:])
        resources["rate"].check(owner)
        return owner

    Owner = Annotated[UUID, Depends(owned)]
    Limit = Annotated[int, Query(ge=1, le=100)]
    Cursor = Annotated[str | None, Query(max_length=1024)]
    Key = Annotated[UUID, Header(alias="Idempotency-Key")]

    @api.get("/healthz", operation_id="getHealth")
    async def health():
        return {"status": "ok"}

    @api.get("/v1/documents", response_model=DocumentList, operation_id="listDocuments")
    async def list_documents(
        request: Request, owner: Owner, cursor: Cursor = None, limit: Limit = 50
    ):
        return await request.app.state.resources["repo"].list_rows(
            owner, "documents", cursor, limit
        )

    @api.post(
        "/v1/documents",
        response_model=Accepted,
        status_code=202,
        operation_id="uploadDocument",
    )
    async def upload(
        request: Request,
        owner: Owner,
        idempotency_key: Key,
        file: Annotated[UploadFile, File()],
        title: Annotated[str | None, Form(min_length=1, max_length=200)] = None,
    ):
        r = request.app.state.resources
        if file.content_type != "application/pdf":
            raise APIError(
                415, "unsupported_media_type", "Upload an application/pdf document."
            )
        filename = (file.filename or "document.pdf").replace("\\", "/").split("/")[-1][
            :255
        ] or "document.pdf"
        document_title = title or filename[:200]
        identity = uuid4()
        object_key = f"{owner}/{identity}/original.pdf"
        with SpooledTemporaryFile(max_size=2 * 1024 * 1024) as staged:
            size = 0
            sha = hashlib.sha256()
            while data := await file.read(1024 * 1024):
                size += len(data)
                if size > r["config"].max_upload_bytes:
                    raise APIError(
                        413, "upload_too_large", "PDF exceeds the upload limit."
                    )
                sha.update(data)
                staged.write(data)
            staged.seek(0)
            if size == 0 or staged.read(5) != b"%PDF-":
                raise APIError(415, "unsupported_media_type", "The file is not a PDF.")
            replay = await r["repo"].reserve(
                owner,
                "upload_document",
                idempotency_key,
                digest(
                    {
                        "filename": filename,
                        "title": document_title,
                        "sha256": sha.hexdigest(),
                        "size": size,
                    }
                ),
                {"document_id": identity},
            )
            if replay is not None:
                return replay
            try:
                await r["storage"].upload(object_key, staged)
                return await r["repo"].create_document(
                    owner,
                    identity,
                    document_title,
                    filename,
                    size,
                    sha.hexdigest(),
                    idempotency_key,
                    r["config"].owner_storage_quota_bytes,
                )
            except Exception as error:
                if isinstance(error, asyncpg.PostgresError) and error.sqlstate == "PR001":
                    error = conflict("Account writes are unavailable.")
                safe = (
                    error
                    if isinstance(error, APIError)
                    else APIError(
                        502,
                        "storage_unavailable",
                        "Document storage is unavailable.",
                        True,
                    )
                )
                await r["repo"].finish(
                    owner, "upload_document", idempotency_key, safe.body(), safe.status, {"document_id": identity}
                )
                try:
                    # An ambiguous commit must never cause removal of a committed PDF.
                    if not await r["repo"].source_exists(owner, identity):
                        await r["storage"].delete_keys("documents", [object_key])
                except Exception:
                    logger.error(
                        "upload_cleanup_pending",
                        extra={
                            "safe_code": "UPLOAD_CLEANUP_PENDING",
                            "document_id": str(identity),
                        },
                    )
                raise safe from None
            finally:
                await file.close()

    @api.get(
        "/v1/documents/{document_id}",
        response_model=Document,
        operation_id="getDocument",
    )
    async def get_document(document_id: UUID, request: Request, owner: Owner):
        return await request.app.state.resources["repo"].document(owner, document_id)

    @api.patch(
        "/v1/documents/{document_id}",
        response_model=Document,
        operation_id="renameDocument",
    )
    async def rename_document(
        document_id: UUID, data: TitleInput, request: Request, owner: Owner
    ):
        return await request.app.state.resources["repo"].rename(
            owner, "documents", document_id, data.title
        )

    @api.delete(
        "/v1/documents/{document_id}",
        response_model=Document,
        status_code=202,
        operation_id="deleteDocument",
    )
    async def delete_document(document_id: UUID, request: Request, owner: Owner):
        return await request.app.state.resources["repo"].delete_document(
            owner, document_id
        )

    @api.post(
        "/v1/documents/{document_id}/retry",
        response_model=Accepted,
        status_code=202,
        operation_id="retryDocument",
    )
    async def retry(document_id: UUID, request: Request, owner: Owner):
        return await request.app.state.resources["repo"].retry(owner, document_id)

    @api.get(
        "/v1/documents/{document_id}/jobs/latest",
        response_model=Job,
        operation_id="getLatestDocumentJob",
    )
    async def job(document_id: UUID, request: Request, owner: Owner):
        return await request.app.state.resources["repo"].latest_job(owner, document_id)

    @api.get(
        "/v1/documents/{document_id}/pages",
        response_model=PageList,
        operation_id="listDocumentPages",
    )
    async def pages(document_id: UUID, request: Request, owner: Owner):
        return await request.app.state.resources["repo"].pages(owner, document_id)

    async def sign(request, owner, document, page=None):
        r = request.app.state.resources
        try:
            return await r["repo"].sign_asset(owner, document, page, r["storage"])
        except (httpx.HTTPError, ValueError, TimeoutError):
            raise APIError(
                502, "storage_unavailable", "Source storage is unavailable.", True
            ) from None

    @api.get(
        "/v1/documents/{document_id}/content",
        response_model=SignedAsset,
        operation_id="getDocumentContent",
    )
    async def content(
        document_id: UUID, request: Request, response: Response, owner: Owner
    ):
        response.headers["Cache-Control"] = "no-store"
        return await sign(request, owner, document_id)

    @api.get(
        "/v1/documents/{document_id}/pages/{page_id}/image",
        response_model=SignedAsset,
        operation_id="getPageImage",
    )
    async def image(
        document_id: UUID,
        page_id: UUID,
        request: Request,
        response: Response,
        owner: Owner,
    ):
        response.headers["Cache-Control"] = "no-store"
        return await sign(request, owner, document_id, page_id)

    @api.get(
        "/v1/conversations",
        response_model=ConversationList,
        operation_id="listConversations",
    )
    async def list_conversations(
        request: Request, owner: Owner, cursor: Cursor = None, limit: Limit = 50
    ):
        return await request.app.state.resources["repo"].list_rows(
            owner, "conversations", cursor, limit
        )

    @api.post(
        "/v1/conversations",
        response_model=Conversation,
        status_code=201,
        operation_id="createConversation",
    )
    async def create_conversation(
        data: ConversationInput, request: Request, owner: Owner
    ):
        return await request.app.state.resources["repo"].create_conversation(
            owner, data
        )

    @api.get(
        "/v1/conversations/{conversation_id}",
        response_model=Conversation,
        operation_id="getConversation",
    )
    async def get_conversation(conversation_id: UUID, request: Request, owner: Owner):
        return await request.app.state.resources["repo"].conversation(
            owner, conversation_id
        )

    @api.patch(
        "/v1/conversations/{conversation_id}",
        response_model=Conversation,
        operation_id="renameConversation",
    )
    async def rename_conversation(
        conversation_id: UUID, data: TitleInput, request: Request, owner: Owner
    ):
        return await request.app.state.resources["repo"].rename(
            owner, "conversations", conversation_id, data.title
        )

    @api.delete(
        "/v1/conversations/{conversation_id}",
        status_code=204,
        operation_id="deleteConversation",
    )
    async def delete_conversation(
        conversation_id: UUID, request: Request, owner: Owner
    ):
        await request.app.state.resources["repo"].delete_conversation(
            owner, conversation_id
        )
        return Response(status_code=204)

    @api.get(
        "/v1/conversations/{conversation_id}/messages",
        response_model=MessageList,
        operation_id="listMessages",
    )
    async def messages(
        conversation_id: UUID,
        request: Request,
        owner: Owner,
        cursor: Cursor = None,
        limit: Limit = 50,
    ):
        return await request.app.state.resources["repo"].list_rows(
            owner, "messages", cursor, limit, conversation_id
        )

    @api.post(
        "/v1/conversations/{conversation_id}/messages",
        response_model=Turn,
        status_code=201,
        operation_id="askQuestion",
    )
    async def ask(
        conversation_id: UUID,
        data: Question,
        request: Request,
        owner: Owner,
        idempotency_key: Key,
    ):
        r = request.app.state.resources
        user_id, assistant_id = uuid4(), uuid4()
        replay = await r["repo"].reserve(
            owner,
            "create_message",
            idempotency_key,
            digest({"conversation_id": conversation_id, **data.model_dump()}),
            {
                "user_id": user_id,
                "assistant_id": assistant_id,
                "conversation_id": conversation_id,
            },
        )
        if replay is not None:
            return replay
        try:
            indexes, history = await r["repo"].start_turn(
                owner, conversation_id, data, user_id, assistant_id, idempotency_key
            )
            async with asyncio.timeout(90):
                retrieved = await r["ai"].call(
                    "/internal/v1/retrieve",
                    {
                        "owner_id": owner,
                        "indexes": indexes,
                        "query": data.content,
                        "top_k": data.top_k,
                    },
                )
                hits = await r["repo"].validate_hits(
                    owner, indexes, retrieved["hits"], data.top_k
                )
                answer = await r["ai"].call(
                    "/internal/v1/answers",
                    {
                        "owner_id": owner,
                        "question": data.content,
                        "sources": hits,
                        "history": history,
                    },
                )
            return await r["repo"].complete_turn(
                owner,
                conversation_id,
                user_id,
                assistant_id,
                idempotency_key,
                answer,
                hits,
            )
        except Exception as error:
            if isinstance(error, asyncpg.PostgresError) and error.sqlstate == "PR001":
                error = conflict("Account writes are unavailable.")
            safe = (
                error
                if isinstance(error, APIError)
                else APIError(
                    504 if isinstance(error, TimeoutError) else 502,
                    "ai_timeout"
                    if isinstance(error, TimeoutError)
                    else "ai_unavailable",
                    "The answer could not be completed.",
                    True,
                )
            )
            await r["repo"].fail_turn(owner, assistant_id, idempotency_key, safe)
            raise safe from None

    return api


app = create_app()
