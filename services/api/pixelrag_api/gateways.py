import hashlib
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx

from .config import Settings
from .errors import APIError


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

        response = await self.client.post(
            self.base + "/object/documents/" + quote(key, safe="/"),
            headers={
                **self.headers,
                "Content-Type": "application/pdf",
                "x-upsert": "false",
            },
            content=chunks(),
            timeout=120,
        )
        response.raise_for_status()

    async def read_json(self, bucket: str, key: str) -> dict:
        response = await self.client.get(
            self.base + "/object/authenticated/" + bucket + "/" + quote(key, safe="/"),
            headers=self.headers,
            timeout=30,
        )
        response.raise_for_status()
        if len(response.content) > 4 * 1024 * 1024:
            raise ValueError("Manifest too large")
        return response.json()

    async def verify_object(
        self, bucket: str, key: str, expected_hash: str, maximum: int
    ) -> None:
        digest = hashlib.sha256()
        size = 0
        async with self.client.stream(
            "GET",
            self.base + "/object/authenticated/" + bucket + "/" + quote(key, safe="/"),
            headers=self.headers,
            timeout=120,
        ) as response:
            response.raise_for_status()
            async for data in response.aiter_bytes():
                size += len(data)
                if size > maximum:
                    raise ValueError("Artifact exceeds size limit")
                digest.update(data)
        if size == 0 or digest.hexdigest() != expected_hash:
            raise ValueError("Artifact checksum mismatch")

    async def sign(self, bucket: str, key: str, content_type: str) -> dict:
        ttl = self.settings.signed_url_ttl_seconds
        response = await self.client.post(
            self.base + "/object/sign/" + bucket + "/" + quote(key, safe="/"),
            headers=self.headers,
            json={"expiresIn": ttl},
        )
        response.raise_for_status()
        signed = response.json().get("signedURL", response.json().get("signedUrl"))
        if (
            not isinstance(signed, str)
            or not signed.startswith("/")
            or signed.startswith("//")
        ):
            raise ValueError("Unexpected signed URL")
        return {
            "url": self.settings.supabase_url.rstrip("/") + "/storage/v1" + signed,
            "expires_at": datetime.now(timezone.utc) + timedelta(seconds=ttl),
            "content_type": content_type,
        }

    async def delete_keys(self, bucket: str, keys: list[str]) -> None:
        if not keys:
            return
        response = await self.client.request(
            "DELETE",
            self.base + "/object/" + bucket,
            headers=self.headers,
            json={"prefixes": keys},
            timeout=60,
        )
        response.raise_for_status()

    async def purge(self, owner: str, document: str) -> None:
        prefix = f"{owner}/{document}"
        for bucket in ("documents", "page-images", "retrieval-artifacts"):
            pending = [prefix]
            while pending:
                path = pending.pop()
                # Delete each page before listing again at offset zero; avoids skipped objects.
                while True:
                    response = await self.client.post(
                        self.base + "/object/list/" + bucket,
                        headers=self.headers,
                        json={"prefix": path, "limit": 100, "offset": 0},
                        timeout=30,
                    )
                    response.raise_for_status()
                    entries = response.json()
                    if not entries:
                        break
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
        response = await self.client.post(
            self.base + "/object/list/" + bucket,
            headers=self.headers,
            json={"prefix": prefix, "limit": 1000, "offset": 0},
        )
        response.raise_for_status()
        entries = response.json()
        for entry in entries:
            key = scoped_key(prefix + "/" + entry["name"], owner, document)
            if entry.get("id") is None:
                await self._purge_folder(bucket, key, owner, document)
            else:
                await self.delete_keys(bucket, [key])
        if len(entries) == 1000:
            await self._purge_folder(bucket, prefix, owner, document)


class AI:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client

    async def call(self, path: str, payload: dict, timeout: float = 90) -> dict:
        try:
            response = await self.client.post(
                self.settings.ai_service_url.rstrip("/") + path,
                headers={
                    "Authorization": "Bearer "
                    + self.settings.ai_service_token.get_secret_value(),
                    "Content-Type": "application/json",
                },
                content=json.dumps(payload, default=str),
                timeout=timeout,
                follow_redirects=False,
            )
            response.raise_for_status()
            return response.json()
        except httpx.TimeoutException:
            raise APIError(
                504, "ai_timeout", "The AI request timed out.", True
            ) from None
        except (httpx.HTTPError, ValueError):
            raise APIError(
                502, "ai_unavailable", "The AI service is unavailable.", True
            ) from None
