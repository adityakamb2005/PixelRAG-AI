import asyncio
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings
from .errors import APIError


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Ambiguous upstream JSON")
        value[key] = item
    return value


async def bounded_json(
    client: httpx.AsyncClient, method: str, url: str, *, maximum: int,
    timeout: float = 30, headers: dict[str, str] | None = None, **kwargs: Any,
) -> Any:
    """Bound bytes while receiving, not after buffering; enforce a total deadline."""
    async with asyncio.timeout(timeout):
        async with client.stream(
            method, url, headers={**(headers or {}), "Accept-Encoding": "identity"},
            timeout=timeout, follow_redirects=False, **kwargs,
        ) as response:
            response.raise_for_status()
            declared = response.headers.get("content-length")
            if declared is not None and (not declared.isdecimal() or int(declared) > maximum):
                raise ValueError("Upstream response exceeds size limit")
            # The request explicitly asks for identity. Reject unexpected compression
            # before a decoder could inflate a small malicious chunk without a bound.
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError("Unexpected upstream response encoding")
            data = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(data) + len(chunk) > maximum:
                    raise ValueError("Upstream response exceeds size limit")
                data.extend(chunk)
    try:
        def invalid_constant(value: str) -> None:
            raise ValueError("Nonfinite upstream JSON")
        return json.loads(data, object_pairs_hook=_json_object, parse_constant=invalid_constant)
    except (RecursionError, UnicodeError):
        raise ValueError("Invalid upstream JSON") from None


def scoped_key(key: str, owner: str, document: str) -> str:
    if (
        not key.startswith(f"{owner}/{document}/")
        or any(part in {"", ".", ".."} for part in key.split("/"))
        or "\\" in key
        or "%" in key
        or len(key) > 1024
    ):
        raise APIError(502, "ai_unavailable", "Invalid private artifact reference.")
    return key


class Storage:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self.base = settings.supabase_url.rstrip("/") + "/storage/v1"
        key = settings.supabase_service_role_key.get_secret_value()
        self.headers = {"apikey": key}
        # New Supabase secret keys are opaque API keys, not bearer JWTs.
        if not key.startswith("sb_secret_"):
            self.headers["Authorization"] = "Bearer " + key

    async def upload(self, key: str, stream) -> None:
        async def chunks():
            stream.seek(0)
            while data := stream.read(1024 * 1024):
                yield data

        async with asyncio.timeout(120):
            async with self.client.stream(
                "POST", self.base + "/object/documents/" + quote(key, safe="/"),
                headers={**self.headers, "Content-Type": "application/pdf", "x-upsert": "false"},
                content=chunks(), timeout=120, follow_redirects=False,
            ) as response:
                response.raise_for_status()

    async def read_json(self, bucket: str, key: str) -> dict:
        value = await bounded_json(
            self.client, "GET",
            self.base + "/object/authenticated/" + bucket + "/" + quote(key, safe="/"),
            headers=self.headers, timeout=30, maximum=4 * 1024 * 1024,
        )
        if not isinstance(value, dict):
            raise ValueError("Invalid manifest object")
        return value

    async def verify_object(
        self, bucket: str, key: str, expected_hash: str, maximum: int
    ) -> None:
        digest = hashlib.sha256()
        size = 0
        async with asyncio.timeout(120):
            async with self.client.stream(
                "GET", self.base + "/object/authenticated/" + bucket + "/" + quote(key, safe="/"),
                headers={**self.headers, "Accept-Encoding": "identity"}, timeout=120, follow_redirects=False,
            ) as response:
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError("Unexpected artifact encoding")
                async for data in response.aiter_bytes(chunk_size=65536):
                    size += len(data)
                    if size > maximum:
                        raise ValueError("Artifact exceeds size limit")
                    digest.update(data)
        if size == 0 or digest.hexdigest() != expected_hash:
            raise ValueError("Artifact checksum mismatch")

    async def sign(self, bucket: str, key: str, content_type: str) -> dict:
        ttl = self.settings.signed_url_ttl_seconds
        object_path = "/object/sign/" + bucket + "/" + quote(key, safe="/")
        value = await bounded_json(
            self.client, "POST", self.base + object_path,
            headers=self.headers, json={"expiresIn": ttl}, maximum=65536,
        )
        if not isinstance(value, dict):
            raise ValueError("Invalid signing response")
        signed = value.get("signedURL", value.get("signedUrl"))
        prefix = object_path + "?token="
        if (not isinstance(signed, str) or not signed.startswith(prefix)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+", signed[len(prefix):])
                or ("signedUrl" in value and value["signedUrl"] != signed)):
            raise ValueError("Unexpected signed URL")
        return {
            "url": self.base + signed,
            "expires_at": datetime.now(timezone.utc) + timedelta(seconds=ttl),
            "content_type": content_type,
        }

    async def delete_keys(self, bucket: str, keys: list[str]) -> None:
        if not keys:
            return
        async with asyncio.timeout(60):
            async with self.client.stream(
                "DELETE", self.base + "/object/" + bucket, headers=self.headers,
                json={"prefixes": keys}, timeout=60, follow_redirects=False,
            ) as response:
                response.raise_for_status()

    async def purge(self, owner: str, document: str) -> None:
        prefix = f"{owner}/{document}"
        for bucket in ("documents", "page-images", "retrieval-artifacts"):
            pending = [prefix]
            while pending:
                path = pending.pop()
                # Delete each page before listing again at offset zero; avoids skipped objects.
                previous = None
                while True:
                    entries = await bounded_json(
                        self.client, "POST",
                        self.base + "/object/list/" + bucket,
                        headers=self.headers,
                        json={"prefix": path, "limit": 100, "offset": 0},
                        timeout=30, maximum=4 * 1024 * 1024,
                    )
                    if not isinstance(entries, list) or len(entries) > 100:
                        raise ValueError("Invalid storage listing")
                    if not entries:
                        break
                    names = tuple(sorted(entry["name"] for entry in entries))
                    if names == previous:
                        raise ValueError("Storage cleanup made no progress")
                    previous = names
                    files = []
                    for entry in entries:
                        name = entry["name"]
                        key = scoped_key(path + "/" + name, owner, document)
                        if entry.get("id") is None:
                            # Process nested directories immediately, otherwise repeated offset0 lists loop.
                            await self._purge_folder(bucket, key, owner, document)
                        else:
                            files.append(key)
                    await self.delete_keys(bucket, files)

    async def _purge_folder(
        self, bucket: str, prefix: str, owner: str, document: str
    ) -> None:
        previous = None
        while True:
            entries = await bounded_json(
                self.client, "POST",
                self.base + "/object/list/" + bucket,
                headers=self.headers,
                json={"prefix": prefix, "limit": 1000, "offset": 0},
                maximum=4 * 1024 * 1024,
            )
            if not isinstance(entries, list) or len(entries) > 1000:
                raise ValueError("Invalid storage listing")
            names = tuple(sorted(entry["name"] for entry in entries))
            if names and names == previous:
                raise ValueError("Storage cleanup made no progress")
            previous = names
            files = []
            for entry in entries:
                key = scoped_key(prefix + "/" + entry["name"], owner, document)
                if entry.get("id") is None:
                    await self._purge_folder(bucket, key, owner, document)
                else:
                    files.append(key)
            # Supabase accepts at most 1,000 paths per remove request. Batch this
            # bounded page, then relist offset zero so deleted keys cannot be skipped.
            await self.delete_keys(bucket, files)
            if len(entries) < 1000:
                return


class AI:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client

    async def call(self, path: str, payload: dict, timeout: float = 90) -> dict:
        try:
            value = await bounded_json(
                self.client, "POST",
                self.settings.ai_service_url.rstrip("/") + path,
                headers={
                    "Authorization": "Bearer "
                    + self.settings.ai_service_token.get_secret_value(),
                    "Content-Type": "application/json",
                },
                content=json.dumps(payload, default=str),
                timeout=timeout, maximum=4 * 1024 * 1024,
            )
            if not isinstance(value, dict):
                raise ValueError("Invalid AI response object")
            return value
        except (httpx.TimeoutException, TimeoutError):
            raise APIError(
                504, "ai_timeout", "The AI request timed out.", True
            ) from None
        except (httpx.HTTPError, ValueError):
            raise APIError(
                502, "ai_unavailable", "The AI service is unavailable.", True
            ) from None
