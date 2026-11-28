"""Stop raw HTTP failures before Starlette/Uvicorn can log private exceptions."""
import asyncio
import logging
from collections.abc import Callable

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .errors import APIError


log = logging.getLogger("pixelrag_api")


def origin_is_allowed(origin: str, configured: str) -> bool:
    return origin in {value.strip() for value in configured.split(",")}


class APIFailureBoundary:
    def __init__(self, app: ASGIApp, allowed_origin: Callable[[str], bool]):
        self.app, self.allowed_origin = app, allowed_origin

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        response_started = disconnected = False

        async def observed_receive() -> Message:
            nonlocal disconnected
            message = await receive()
            disconnected |= message["type"] == "http.disconnect"
            return message

        async def observed_send(message: Message) -> None:
            nonlocal response_started
            if disconnected:
                return
            if message["type"] == "http.response.start":
                # Mark before transport I/O: a failed send must never trigger a
                # second status line or expose the original transport exception.
                response_started = True
            await send(message)

        try:
            await self.app(scope, observed_receive, observed_send)
        except asyncio.CancelledError:
            raise
        except Exception:
            if disconnected:
                return
            log.error("request_failed", extra={"safe_code": "INTERNAL_ERROR"})
            if response_started:
                raise RuntimeError("Public API response failed after headers were sent.") from None
            try:
                response = JSONResponse(
                    APIError(500, "internal_error", "The request could not be completed.", True).body(),
                    status_code=500,
                )
                # This guard wraps CORS as well as routing/body limits. Its rare
                # fallback uses the same validated explicit-origin predicate.
                origin = Headers(scope=scope).get("origin")
                if origin is not None:
                    response.headers["Access-Control-Expose-Headers"] = "Retry-After"
                    if self.allowed_origin(origin):
                        response.headers["Access-Control-Allow-Origin"] = origin
                        response.headers.add_vary_header("Origin")
                await response(scope, observed_receive, observed_send)
            except asyncio.CancelledError:
                raise
            except Exception:
                raise RuntimeError("Public API failure response could not be sent.") from None
