"""Bounded transport regressions; every upstream response is an explicit fixture."""
import asyncio
from io import BytesIO

import httpx
import pytest

from pixelrag_api.auth import JWTVerifier
from pixelrag_api.errors import APIError
from pixelrag_api.gateways import AI, Storage, bounded_json
from test_auth import token_material


class TrackingStream(httpx.AsyncByteStream):
    def __init__(self, chunks, delay=0):
        self.chunks, self.delay = chunks, delay
        self.consumed = 0
        self.closed = False
        self.started = asyncio.Event()

    async def __aiter__(self):
        self.started.set()
        for chunk in self.chunks:
            if self.delay:
                await asyncio.sleep(self.delay)
            self.consumed += 1
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("declared", [None, "1"])
async def test_stream_limit_stops_receiving_before_buffering_entire_body(declared):
    stream = TrackingStream([b"x" * 65536] * 10)
    headers = {} if declared is None else {"Content-Length": declared}
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, headers=headers, stream=stream)
    )) as client:
        with pytest.raises(ValueError, match="size limit"):
            await bounded_json(client, "GET", "https://fixture.invalid", maximum=65536)
    assert stream.consumed == 2 and stream.closed


async def test_declared_oversize_is_rejected_without_reading_any_body():
    stream = TrackingStream([b"PRIVATE upstream body"])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"Content-Length": "1000000"}, stream=stream
    ))) as client:
        with pytest.raises(ValueError, match="size limit"):
            await bounded_json(client, "GET", "https://fixture.invalid", maximum=100)
    assert stream.consumed == 0 and stream.closed


@pytest.mark.parametrize("body", [b'{"id":1,"id":2}', b'{"value":NaN}', b'{"value":Infinity}', b'{"a":'])
async def test_malformed_or_ambiguous_json_cannot_be_an_ai_response(settings, body):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))) as client:
        with pytest.raises(APIError) as error:
            await AI(settings, client).call("/internal/v1/retrieve", {})
    assert error.value.code == "ai_unavailable" and error.value.status == 502


async def test_absolute_deadline_stops_a_trickling_response_and_closes_transport(settings):
    stream = TrackingStream([b" "] * 100, delay=0.02)
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, stream=stream)
    )) as client:
        with pytest.raises(APIError) as error:
            await AI(settings, client).call("/internal/v1/retrieve", {}, timeout=0.05)
    assert error.value.status == 504 and error.value.code == "ai_timeout"
    assert stream.consumed < 100 and stream.closed


async def test_cancellation_propagates_and_closes_inflight_response():
    stream = TrackingStream([b" "] * 100, delay=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, stream=stream)
    )) as client:
        task = asyncio.create_task(bounded_json(client, "GET", "https://fixture.invalid", maximum=1000))
        await stream.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert stream.consumed == 0 and stream.closed


async def test_unexpected_compression_is_rejected_before_decompression():
    stream = TrackingStream([b"not read or inflated"])
    seen = []
    def response(request):
        seen.append(request)
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=stream)
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        with pytest.raises(ValueError, match="encoding"):
            await bounded_json(client, "GET", "https://fixture.invalid", maximum=1000)
    assert seen[0].headers["Accept-Encoding"] == "identity"
    assert stream.consumed == 0 and stream.closed


@pytest.mark.parametrize("operation", ["upload", "read", "verify", "sign", "delete", "purge"])
async def test_storage_redirect_never_forwards_server_credentials_even_with_redirecting_client(settings, operation):
    seen = []
    def response(request):
        seen.append(request)
        return httpx.Response(307, headers={"Location": "https://other.invalid/collect"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response), follow_redirects=True) as client:
        storage = Storage(settings, client)
        with pytest.raises(httpx.HTTPStatusError):
            if operation == "upload":
                await storage.upload("owner/document/original.pdf", BytesIO(b"%PDF-fixture"))
            elif operation == "read":
                await storage.read_json("retrieval-artifacts", "owner/document/manifest.json")
            elif operation == "verify":
                await storage.verify_object("page-images", "owner/document/page.png", "f" * 64, 1024)
            elif operation == "sign":
                await storage.sign("documents", "owner/document/original.pdf", "application/pdf")
            elif operation == "delete":
                await storage.delete_keys("documents", ["owner/document/original.pdf"])
            else:
                await storage.purge("owner", "document")
    assert len(seen) == 1 and seen[0].url.host == "example.supabase.co"


async def test_storage_manifest_limit_applies_before_reading_and_requires_object(settings):
    oversized = TrackingStream([b"PRIVATE discarded body"])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"Content-Length": str(4 * 1024 * 1024 + 1)}, stream=oversized
    ))) as client:
        with pytest.raises(ValueError, match="size limit"):
            await Storage(settings, client).read_json("retrieval-artifacts", "owner/doc/manifest.json")
    assert oversized.consumed == 0 and oversized.closed
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[]))) as client:
        with pytest.raises(ValueError, match="manifest object"):
            await Storage(settings, client).read_json("retrieval-artifacts", "owner/doc/manifest.json")


async def test_jwks_oversize_is_rejected_before_reading_and_no_key_is_cached(settings):
    _, _, token = token_material(settings)
    stream = TrackingStream([b"PRIVATE discarded key body"])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"Content-Length": "131073"}, stream=stream
    ))) as client:
        verifier = JWTVerifier(settings, client)
        with pytest.raises(APIError) as error:
            await verifier.verify(token)
        assert verifier.keys == {}
    assert error.value.status == 401 and stream.consumed == 0 and stream.closed


async def test_jwks_redirect_is_rejected_even_with_redirecting_client(settings):
    _, _, token = token_material(settings)
    seen = []
    def response(request):
        seen.append(request)
        return httpx.Response(307, headers={"Location": "https://other.invalid/jwks"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response), follow_redirects=True) as client:
        with pytest.raises(APIError) as error:
            await JWTVerifier(settings, client).verify(token)
    assert error.value.status == 401 and len(seen) == 1
