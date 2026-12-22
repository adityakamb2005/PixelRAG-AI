"""Private HTTP completion events with a deliberately closed set of safe fields."""
import asyncio
import json
import logging
import time
from uuid import uuid4

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


log = logging.getLogger("pixelrag_ai.http")
_OPERATIONS = {
    "/healthz": "health",
    "/internal/v1/indexes/build": "build",
    "/internal/v1/retrieve": "retrieve",
    "/internal/v1/answers": "answer",
}
_VLM_FAILURE_CODES = {"ai_timeout", "ai_unavailable", "invalid_vlm_response", "vlm_not_configured"}


def configure_events() -> None:
    # Configure only this logger. HTTPX/SDK logs can contain URLs and must not be
    # enabled globally as a side effect of adding application telemetry.
    if not any(handler.name == "pixelrag-safe-json" for handler in log.handlers):
        handler = logging.StreamHandler()
        handler.set_name("pixelrag-safe-json")
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


class RequestTelemetry:
    def __init__(self, app: ASGIApp):
        self.app = app
        configure_events()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = str(uuid4())  # Never trust a caller-supplied correlation ID.
        scope.setdefault("state", {})["request_id"] = request_id
        path = scope["path"]
        root = scope.get("root_path", "")
        if root and path.startswith(root) and path[len(root):].startswith("/"):
            path = path[len(root):]
        operation = _OPERATIONS.get(path, "unmatched")
        method = scope.get("method", "")
        method = method if method in {"GET", "POST", "HEAD", "OPTIONS"} else "OTHER"
        started, status, disconnected, outcome = time.monotonic(), None, False, None

        async def observed_receive() -> Message:
            nonlocal disconnected
            event = await receive()
            disconnected |= event["type"] == "http.disconnect"
            return event

        async def observed_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, observed_receive, observed_send)
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except Exception:
            outcome = "failed"
            if status is not None:
                # Do not send a second status line or let a raw exception/cause
                # containing document/provider details reach Uvicorn's traceback.
                raise RuntimeError("Private response failed after headers were sent.") from None
            try:
                await JSONResponse(status_code=500, content={"error": {
                    "code": "internal_error", "message": "The private AI request could not be completed.",
                    "request_id": request_id, "retryable": False,
                }})(scope, observed_receive, observed_send)
            except Exception:
                raise RuntimeError("Private failure response could not be sent.") from None
        finally:
            event = {
                "event": "private_http_completed", "request_id": request_id,
                "operation": operation, "method": method, "status_code": status,
                "outcome": outcome or ("disconnected" if disconnected else "completed" if status is not None else "no_response"),
                "duration_seconds": round(max(0, time.monotonic() - started), 6),
            }
            state = scope["state"]
            empty = state.get("empty_retrieval")
            if operation == "retrieve" and status == 200 and type(empty) is bool:
                event["empty_retrieval"] = empty
            failure_code = state.get("engine_error_code")
            if (operation == "answer" and status in {502, 503, 504}
                    and isinstance(failure_code, str) and failure_code in _VLM_FAILURE_CODES):
                event["failure_code"] = failure_code
            log.info(json.dumps(event, separators=(",", ":")))
