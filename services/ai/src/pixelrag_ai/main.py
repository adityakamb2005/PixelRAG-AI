import hmac
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .config import Settings
from .embedding import OfficialPixelRAGEmbedder
from .engine import VisualEngine
from .errors import EngineError
from .models import AnswerRequest, AnswerResponse, BuildRequest, BuildResponse, RetrieveRequest, RetrieveResponse
from .request_limits import PrivateRequestBodyLimit
from .storage import SupabaseObjectStore
from .telemetry import RequestTelemetry
from .vlm import HostedVLM


def create_app(settings: Settings | None = None, engine: VisualEngine | None = None, vlm: HostedVLM | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = engine or VisualEngine(settings, SupabaseObjectStore(settings), OfficialPixelRAGEmbedder(settings))
    vlm = vlm or HostedVLM(settings, engine)
    application = FastAPI(title="PixelRAG AI private service", docs_url=None, redoc_url=None, openapi_url=None)
    application.add_middleware(PrivateRequestBodyLimit)
    application.add_middleware(RequestTelemetry)

    def service_auth(authorization: str | None = Header(default=None)) -> None:
        if not settings.service_token or "REPLACE_" in settings.service_token:
            raise EngineError("configuration_missing", "Private service authentication is not configured.", 503)
        expected = f"Bearer {settings.service_token}"
        if authorization is None or not hmac.compare_digest(authorization.encode(), expected.encode()):
            raise EngineError("unauthenticated", "Valid private service authentication is required.", 401)

    @application.exception_handler(EngineError)
    async def engine_error(request: Request, exc: EngineError):
        request.state.engine_error_code = exc.code
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message, "request_id": request.state.request_id, "retryable": exc.retryable}})

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"error": {"code": "validation_error", "message": "Request does not match the private API contract.", "request_id": request.state.request_id, "retryable": False}})

    @application.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        return JSONResponse(status_code=500, content={"error": {"code": "internal_error", "message": "The private AI request could not be completed.", "request_id": str(uuid4()), "retryable": False}})

    @application.get("/healthz")
    def health():
        return {"status": "ok"}

    @application.post("/internal/v1/indexes/build", response_model=BuildResponse, dependencies=[Depends(service_auth)])
    def build(request: BuildRequest):
        return engine.build(request)

    @application.post("/internal/v1/retrieve", response_model=RetrieveResponse, response_model_exclude_none=True, dependencies=[Depends(service_auth)])
    def retrieve(request: Request, body: RetrieveRequest):
        response = engine.retrieve(body)
        request.state.empty_retrieval = not response.hits
        return response

    @application.post("/internal/v1/answers", response_model=AnswerResponse, dependencies=[Depends(service_auth)])
    def answer(request: AnswerRequest):
        return vlm.answer(request)

    return application


app = create_app()
