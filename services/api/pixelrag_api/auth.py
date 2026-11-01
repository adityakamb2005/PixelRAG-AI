import asyncio
import time
from uuid import UUID

import httpx
import jwt

from .config import Settings
from .errors import APIError
from .gateways import bounded_json


class JWTVerifier:
    """Project-pinned JWKS; asymmetric algorithms only, with bounded refreshes."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self.keys: dict[str, dict] = {}
        self.refreshed: float | None = None
        self.lock = asyncio.Lock()

    async def verify(self, token: str) -> UUID:
        try:
            header = jwt.get_unverified_header(token)
            algorithm, kid = header.get("alg"), header.get("kid")
            if algorithm not in {"RS256", "ES256"} or not isinstance(kid, str):
                raise ValueError("Unsupported JWT")
            async with self.lock:
                age = float("inf") if self.refreshed is None else time.monotonic() - self.refreshed
                if age > 600 or (kid not in self.keys and age > 30):
                    value = await bounded_json(
                        self.client, "GET", self.settings.supabase_jwks_url,
                        timeout=10, maximum=131072,
                    )
                    keys = value["keys"]
                    if (
                        not isinstance(keys, list)
                        or len(keys) > 100
                        or any(not isinstance(key, dict) for key in keys)
                    ):
                        raise ValueError("Invalid JWKS")
                    candidates = [key for key in keys if key.get("kty") in {"RSA", "EC"}
                                  and key.get("use", "sig") == "sig"]
                    if (any(not isinstance(key.get("kid"), str) for key in candidates)
                            or len({key["kid"] for key in candidates}) != len(candidates)):
                        raise ValueError("Ambiguous JWKS key identifiers")
                    self.keys = {
                        key["kid"]: key
                        for key in candidates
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
        except (ValueError, KeyError, TypeError, OverflowError, jwt.PyJWTError, httpx.HTTPError, TimeoutError):
            raise APIError(
                401, "unauthenticated", "A valid user session is required."
            ) from None
