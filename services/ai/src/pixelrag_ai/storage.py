import asyncio
from typing import Protocol
from urllib.parse import quote

import httpx

from .config import Settings
from .errors import EngineError
from .http_limits import (
    READ_CHUNK_SIZE,
    ResponseLimitError,
    append_chunk,
    check_response_headers,
    finish_body,
)
from .models import StorageRef
from .vlm_runtime import provider_loop


# Supabase acknowledgement/error envelopes contain object metadata, never the
# uploaded artifact. Allow ample key/error metadata without retaining arbitrary
# remote data. Preserve the existing 60-second policy as a whole-operation budget.
STORAGE_REPLY_MAX_BYTES = 65_536
STORAGE_TIMEOUT_SECONDS = 60


async def _close(resource: httpx.Response | httpx.AsyncClient, deadline: float, completed: bool) -> None:
    try:
        async with asyncio.timeout_at(deadline):
            await resource.aclose()
    except (TimeoutError, httpx.HTTPError, OSError):
        if completed:
            raise  # Cleanup failure cannot turn an ambiguous write into success.


class ObjectStore(Protocol):
    def get(self, ref: StorageRef, max_bytes: int) -> bytes: ...
    def put(self, ref: StorageRef, data: bytes, content_type: str) -> None: ...


class SupabaseObjectStore:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def _url(self, ref: StorageRef) -> str:
        return f"{self.settings.supabase_url}/storage/v1/object/{ref.bucket}/{quote(ref.key, safe='/')}"

    def _headers(self) -> dict[str, str]:
        self.settings.require_storage()
        headers = {"apikey": self.settings.supabase_key}
        # Supabase exchanges opaque secret API keys at its gateway; they are not
        # JWTs and must not be sent as Bearer tokens. Legacy service_role JWTs
        # still require their original Authorization header.
        if not self.settings.supabase_key.startswith("sb_secret_"):
            headers["Authorization"] = f"Bearer {self.settings.supabase_key}"
        return headers

    async def _exchange(self, client: httpx.AsyncClient, method: str, ref: StorageRef,
                        maximum: int, deadline: float, data: bytes | None = None,
                        content_type: str | None = None) -> tuple[httpx.Response, bytes]:
        headers = self._headers() | {"Accept-Encoding": "identity"}
        if method == "POST":
            headers |= {"Content-Type": content_type, "x-upsert": "false"}
        response, completed = None, False
        try:
            outgoing = client.build_request(method, self._url(ref), headers=headers, content=data)
            response = await client.send(outgoing, stream=True)
            if method == "GET":
                # GET errors need no payload at all; never read remote error text.
                if response.status_code == 404:
                    raise EngineError("artifact_not_found", "Requested private artifact is unavailable.", 404)
                response.raise_for_status()
            declared = check_response_headers(response.headers, maximum)
            body = bytearray()
            # Encoding is checked before HTTPX's decoded iterator. Identity bytes
            # have no decompression expansion; chunking bounds each retained append.
            async for chunk in response.aiter_bytes(chunk_size=min(READ_CHUNK_SIZE, maximum + 1)):
                append_chunk(body, chunk, maximum, declared)
            result = finish_body(body, declared)
            completed = True
            return response, result
        except ResponseLimitError as exc:
            if method == "GET" and exc.code == "response_too_large":
                raise EngineError("artifact_too_large", "Private artifact exceeds its size limit.", 413) from exc
            raise
        finally:
            if response is not None:
                await _close(response, deadline, completed)

    async def _operation(self, method: str, ref: StorageRef, maximum: int,
                         data: bytes | None = None, content_type: str | None = None) -> bytes:
        budget = asyncio.timeout(STORAGE_TIMEOUT_SECONDS)
        client, completed = None, False
        try:
            async with budget:
                client = httpx.AsyncClient(transport=self.transport, timeout=STORAGE_TIMEOUT_SECONDS,
                                           follow_redirects=False, trust_env=False)
                reply, body = await self._exchange(client, method, ref, maximum, budget.when(), data, content_type)
                if method == "POST":
                    try:
                        duplicate = reply.status_code == 409 or (
                            reply.status_code == 400 and "Duplicate" in body.decode(reply.encoding, errors="replace"))
                    except (LookupError, UnicodeError) as exc:
                        # A known Python codec need not be a usable text charset.
                        raise ResponseLimitError("invalid_response_text") from exc
                    if duplicate:
                        # Verification shares the original upload budget; never
                        # overwrite or accept a conflicting immutable object.
                        _, existing = await self._exchange(client, "GET", ref, len(data) + 1, budget.when())
                        if existing != data:
                            raise EngineError("artifact_conflict", "Immutable artifact differs from existing content.", 409)
                    else:
                        reply.raise_for_status()
                completed = True
                return body
        finally:
            if client is not None:
                await _close(client, budget.when(), completed)

    def _run(self, method: str, ref: StorageRef, maximum: int,
             data: bytes | None = None, content_type: str | None = None) -> bytes:
        try:
            try:
                # Reuse the existing bounded resolver and owned-loop lifecycle.
                # Timed-out native DNS work must not delay Runner shutdown or
                # release its resolver slot before the native call finishes.
                with asyncio.Runner(loop_factory=provider_loop) as runner:
                    return runner.run(self._operation(method, ref, maximum, data, content_type))
            finally:
                asyncio.set_event_loop(None)
        except ResponseLimitError as exc:
            raise EngineError("storage_unavailable", "Private storage response is invalid.", 502, True) from exc
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise EngineError("storage_unavailable", "Private storage request timed out.", 502, True) from exc
        except (httpx.HTTPError, OSError) as exc:
            raise EngineError("storage_unavailable", "Private storage request failed.", 502, True) from exc

    def get(self, ref: StorageRef, max_bytes: int) -> bytes:
        return self._run("GET", ref, max_bytes)

    def put(self, ref: StorageRef, data: bytes, content_type: str) -> None:
        self._run("POST", ref, STORAGE_REPLY_MAX_BYTES, data, content_type)
