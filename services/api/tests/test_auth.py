import json
import time
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from pixelrag_api.auth import JWTVerifier
from pixelrag_api.errors import APIError


def token_material(settings, **changes):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    key.update(kid="test", alg="RS256", use="sig")
    claims = {
        "sub": str(uuid4()),
        "exp": int(time.time()) + 60,
        "iat": int(time.time()),
        "iss": settings.supabase_jwt_issuer,
        "aud": "authenticated",
        "role": "authenticated",
        **changes,
    }
    token = jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test"})
    return key, claims, token


async def test_real_rsa_signature_and_project_claims(settings):
    key, claims, token = token_material(settings)
    calls = []

    def transport(request):
        calls.append(request.url)
        return httpx.Response(200, json={"keys": [key]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        verifier = JWTVerifier(settings, client)
        assert str(await verifier.verify(token)) == claims["sub"]
        await verifier.verify(token)
        assert len(calls) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"exp": 0},
        {"exp": float("inf")},
        {"iat": float("inf")},
        {"iss": "https://attacker.invalid"},
        {"aud": "other"},
        {"role": "service_role"},
        {"sub": "not-a-uuid"},
        {"iat": int(time.time()) + 3600},
    ],
)
async def test_rejects_invalid_claims(settings, changes):
    key, _, token = token_material(settings, **changes)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"keys": [key]})
        )
    ) as client:
        with pytest.raises(APIError) as error:
            await JWTVerifier(settings, client).verify(token)
        assert error.value.status == 401


async def test_rejects_wrong_signature_hs256_and_unavailable_jwks(settings):
    key, claims, _ = token_material(settings)
    _, _, wrong = token_material(settings)
    hs = jwt.encode(
        claims,
        "test-only-secret-that-is-at-least-thirty-two-characters",
        algorithm="HS256",
        headers={"kid": "test"},
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"keys": [key]})
        )
    ) as client:
        verifier = JWTVerifier(settings, client)
        for token in (wrong, hs, "garbage"):
            with pytest.raises(APIError):
                await verifier.verify(token)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    ) as client:
        with pytest.raises(APIError):
            await JWTVerifier(settings, client).verify(wrong)


async def test_initial_jwks_fetch_is_not_delayed_on_a_recently_booted_host(settings, monkeypatch):
    key, claims, token = token_material(settings)
    monkeypatch.setattr("pixelrag_api.auth.time.monotonic", lambda: 1.0)
    calls = []
    def response(request):
        calls.append(request)
        return httpx.Response(200, json={"keys": [key]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        verifier = JWTVerifier(settings, client)
        assert str(await verifier.verify(token)) == claims["sub"]
        assert str(await verifier.verify(token)) == claims["sub"]
    assert len(calls) == 1


async def test_cached_key_still_checks_session_expiration_on_every_request(settings, monkeypatch):
    key, claims, token = token_material(settings)
    calls = []
    def response(request):
        calls.append(request)
        return httpx.Response(200, json={"keys": [key]})
    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        verifier = JWTVerifier(settings, client)
        assert str(await verifier.verify(token)) == claims["sub"]
        monkeypatch.setattr(jwt.api_jwt, "datetime", Later)
        with pytest.raises(APIError) as error:
            await verifier.verify(token)
    assert error.value.status == 401 and len(calls) == 1


async def test_ambiguous_jwks_identifiers_fail_closed_without_caching(settings):
    key, _, token = token_material(settings)
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"keys": [key, key]})
    )) as client:
        verifier = JWTVerifier(settings, client)
        with pytest.raises(APIError) as error:
            await verifier.verify(token)
        assert verifier.keys == {}
    assert error.value.status == 401


async def test_real_es256_signature_is_verified_without_symmetric_fallback(settings):
    private = ec.generate_private_key(ec.SECP256R1())
    key = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private.public_key()))
    key.update(kid="ec-fixture", alg="ES256", use="sig")
    claims = {"sub": str(uuid4()), "exp": int(time.time()) + 60, "iat": int(time.time()),
              "iss": settings.supabase_jwt_issuer, "aud": "authenticated", "role": "authenticated"}
    token = jwt.encode(claims, private, algorithm="ES256", headers={"kid": key["kid"]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={"keys": [key]})
    )) as client:
        assert str(await JWTVerifier(settings, client).verify(token)) == claims["sub"]
