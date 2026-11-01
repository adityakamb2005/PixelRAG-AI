from typing import Protocol
from urllib.parse import quote

import httpx

from .config import Settings
from .errors import EngineError
from .models import StorageRef


class ObjectStore(Protocol):
    def get(self, ref: StorageRef, max_bytes: int) -> bytes: ...
    def put(self, ref: StorageRef, data: bytes, content_type: str) -> None: ...


class SupabaseObjectStore:
    def __init__(self, settings: Settings):
        self.settings = settings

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

    def get(self, ref: StorageRef, max_bytes: int) -> bytes:
        try:
            with httpx.stream("GET", self._url(ref), headers=self._headers(), timeout=60, follow_redirects=False, trust_env=False) as response:
                if response.status_code == 404:
                    raise EngineError("artifact_not_found", "Requested private artifact is unavailable.", 404)
                response.raise_for_status()
                if int(response.headers.get("Content-Length", "0")) > max_bytes:
                    raise EngineError("artifact_too_large", "Private artifact exceeds its size limit.", 413)
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise EngineError("artifact_too_large", "Private artifact exceeds its size limit.", 413)
                return bytes(data)
        except httpx.HTTPError as exc:
            raise EngineError("storage_unavailable", "Private storage request failed.", 502, True) from exc

    def put(self, ref: StorageRef, data: bytes, content_type: str) -> None:
        headers = self._headers() | {"Content-Type": content_type, "x-upsert": "false"}
        try:
            response = httpx.post(self._url(ref), headers=headers, content=data, timeout=60, follow_redirects=False, trust_env=False)
            if response.status_code == 409 or (response.status_code == 400 and "Duplicate" in response.text):
                # Immutable idempotent retry: never overwrite a different existing object.
                if self.get(ref, len(data) + 1) != data:
                    raise EngineError("artifact_conflict", "Immutable artifact differs from existing content.", 409)
                return
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise EngineError("storage_unavailable", "Private storage upload failed.", 502, True) from exc
