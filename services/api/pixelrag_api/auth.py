import asyncio
import time
from uuid import UUID

import httpx
import jwt

from .config import Settings
from .errors import APIError


class JWTVerifier:
    """Project-pinned JWKS; asymmetric algorithms only, with bounded refreshes."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self.keys: dict[str, dict] = {}
        self.refreshed = 0.0
        self.lock = asyncio.Lock()

    async def verify(self, token: str) -> UUID:
        try:
            header = jwt.get_unverified_header(token)
            algorithm, kid = header.get("alg"), header.get("kid")
            if algorithm not in {"RS256", "ES256"} or not isinstance(kid, str):
                raise ValueError("Unsupported JWT")
            async with self.lock:
                age = time.monotonic() - self.refreshed
                if age > 600 or (kid not in self.keys and age > 30):
                    response = await self.client.get(
                        self.settings.supabase_jwks_url, timeout=10
                    )
                    response.raise_for_status()
                    if len(response.content) > 131072:
                        raise ValueError("Invalid JWKS size")
                    keys = response.json()["keys"]
                    if (
                        not isinstance(keys, list)
                        or len(keys) > 100
                        or any(not isinstance(key, dict) for key in keys)
                    ):
                        raise ValueError("Invalid JWKS")
                    self.keys = {
                        key["kid"]: key
                        for key in keys
                        if key.get("kty") in {"RSA", "EC"}
                        and key.get("use", "sig") == "sig"
                    }
                    self.refreshed = time.monotonic()
                key_data = self.keys[kid]
            if key_data.get("alg", algorithm) != algorithm:
                raise ValueError("Key algorithm mismatch")
            key = jwt.PyJWK.from_dict(key_data, algorithm=algorithm).key
            claims = jwt.decode(
                token,
                key,
                algorithms=[algorithm],
                issuer=self.settings.supabase_jwt_issuer,
                audience=self.settings.supabase_jwt_audience,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
            if claims.get("role") != "authenticated":
                raise ValueError("Not a user session")
            return UUID(claims["sub"])
        except (ValueError, KeyError, TypeError, jwt.PyJWTError, httpx.HTTPError):
            raise APIError(
                401, "unauthenticated", "A valid user session is required."
            ) from None
