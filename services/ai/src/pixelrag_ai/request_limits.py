"""Private listener wire limits, enforced while receiving and before JSON parsing."""
from collections.abc import Mapping
import re
from uuid import uuid4

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


# Build: one 1,024-character key, UUIDs and digest (< 16 KiB even with JSON
# surrogate escaping). Retrieve: 8,000-character query and ten canonical 64-hex
# fingerprints (< 128 KiB). Answer: 20 * 16,000 history characters + 8,000 question
# + ten 1,024-character keys: 4,058,880 bytes at 12 wire bytes/codepoint, leaving
# metadata/ordinary whitespace headroom below 4 MiB. Arbitrary JSON whitespace or
# the schema's uncapped fingerprint string is still subject to this operational
# wire ceiling; model/schema validation is unchanged.
PRIVATE_REQUEST_LIMITS = {
    "/internal/v1/indexes/build": 16 * 1024,
    "/internal/v1/retrieve": 128 * 1024,
    "/internal/v1/answers": 4 * 1024 * 1024,
}
DEFAULT_REQUEST_LIMIT = 16 * 1024


class _BodyProblem(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


class _Disconnected(Exception):
    pass


def _invalid_framing() -> _BodyProblem:
    return _BodyProblem(400, "invalid_request_body", "Private request framing is invalid.")


def _too_large() -> _BodyProblem:
    return _BodyProblem(413, "request_too_large", "Private request exceeds its size limit.")


def _headers(scope: Scope) -> int | None:
    headers = scope.get("headers", [])
    lengths = [value for key, value in headers if key.lower() == b"content-length"]
    if len(lengths) > 1 or (lengths and any(key.lower() == b"transfer-encoding" for key, _ in headers)):
        raise _invalid_framing()
    encodings = [value.strip().lower() for key, value in headers if key.lower() == b"content-encoding"]
    if encodings and encodings != [b"identity"]:
        raise _BodyProblem(415, "unsupported_request_encoding", "Private requests must use identity encoding.")
    if not lengths:
        return None
    # OWS is legal around a header value. No signs, commas, Unicode digits or
    # unbounded integer conversion are accepted; duplicate lengths fail closed.
    value = lengths[0].strip(b" \t")
    if re.fullmatch(rb"[0-9]{1,20}", value) is None:
        raise _invalid_framing()
    return int(value)


class PrivateRequestBodyLimit:
    """Count bytes before forwarding each event; retain no request-body buffer.

    FastAPI can translate receive errors into a parsing response. The send guard
    preserves the original safe size/framing envelope in that case. Disconnects
    suppress responses and cancellation propagates normally.
    """

    def __init__(self, app: ASGIApp, limits: Mapping[str, int] | None = None,
                 default_limit: int = DEFAULT_REQUEST_LIMIT):
        self.app = app
        self.limits = dict(PRIVATE_REQUEST_LIMITS if limits is None else limits)
        self.default_limit = default_limit
        if any(type(limit) is not int or limit < 1 for limit in [default_limit, *self.limits.values()]):
            raise ValueError("Private request limits must be positive integers")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        root_path = scope.get("root_path", "")
        if root_path and path.startswith(root_path):
            suffix = path[len(root_path):]
            if not suffix or suffix.startswith("/"):
                path = suffix  # Match the effective path used by a mounted router.
        limit = self.limits.get(path, self.default_limit)
        problem = None
        disconnected = False
        response_started = False
        replaced = False
        received = 0

        async def reject(error: _BodyProblem) -> None:
            nonlocal response_started, replaced
            if response_started:
                # Never emit a second status line if a non-JSON consumer began a
                # response before reading. The server must abort that response.
                raise error
            response_started = replaced = True
            await JSONResponse(status_code=error.status, content={"error": {
                "code": error.code, "message": error.message,
                "request_id": scope.get("state", {}).get("request_id") or str(uuid4()), "retryable": False,
            }})(scope, receive, send)

        try:
            declared = _headers(scope)
            if declared is not None and declared > limit:
                raise _too_large()
        except _BodyProblem as error:
            return await reject(error)

        async def bounded_receive() -> Message:
            nonlocal received, problem, disconnected
            if disconnected:
                raise _Disconnected()
            if problem is not None:
                raise problem  # A rejected stream cannot resume or drain more data.
            event = await receive()  # Cancellation is deliberately not swallowed.
            if event["type"] == "http.disconnect":
                disconnected = True
                raise _Disconnected()
            if event["type"] != "http.request":
                problem = _invalid_framing()
                raise problem
            chunk = event.get("body", b"")
            if not isinstance(chunk, bytes):
                problem = _invalid_framing()
                raise problem
            # Reject before downstream Request.body() can append this chunk.
            if len(chunk) > limit - received:
                problem = _too_large()
                raise problem
            received += len(chunk)
            if declared is not None and (received > declared or
                    (not event.get("more_body", False) and received != declared)):
                problem = _invalid_framing()
                raise problem
            return event

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if disconnected or replaced:
                return
            if problem is not None:
                return await reject(problem)
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, bounded_receive, guarded_send)
        except _Disconnected:
            return
        except _BodyProblem as error:
            if not replaced and not disconnected:
                await reject(error)
