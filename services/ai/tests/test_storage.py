"""Storage credential compatibility; all keys and HTTP responses are fixtures."""
from contextlib import contextmanager
from dataclasses import replace
from urllib.parse import unquote, urlsplit

import httpx
import pytest

from pixelrag_ai.config import Settings
from pixelrag_ai.errors import EngineError
from pixelrag_ai.http_limits import READ_CHUNK_SIZE
from pixelrag_ai.models import RetrieveRequest, StorageRef
import pixelrag_ai.storage as storage_module
from pixelrag_ai.storage import SupabaseObjectStore
from test_engine import OWNER, setup_engine


class TrackingStream(httpx.SyncByteStream):
    """Explicit raw transport fixture; never an actual Storage service."""

    def __init__(self, chunks):
        self.chunks = chunks
        self.reads = 0
        self.closed = False

    def __iter__(self):
        for chunk in self.chunks:
            self.reads += 1
            if isinstance(chunk, BaseException):
                raise chunk
            yield chunk

    def close(self):
        self.closed = True


def download_fixture(monkeypatch, chunks, headers=(), status=200):
    store = SupabaseObjectStore(Settings(supabase_url="https://project.supabase.co", supabase_key="sb_secret_fixture-server-key"))
    ref = StorageRef(bucket="documents", key="owner/document/original.pdf")
    raw = TrackingStream(chunks)
    responses = []

    @contextmanager
    def stream(method, url, **kwargs):
        assert method == "GET"
        assert kwargs["headers"]["Accept-Encoding"] == "identity"
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        assert kwargs["timeout"] == 60
        response = httpx.Response(status, headers=headers, stream=raw, request=httpx.Request(method, url))
        responses.append(response)
        try:
            yield response
        finally:
            response.close()

    monkeypatch.setattr(httpx, "stream", stream)
    return store, ref, raw, responses


@pytest.mark.parametrize("secret", ["sb_secret_fixture-server-key", "fixture-legacy-service-role-jwt"])
def test_storage_reads_and_writes_use_key_appropriate_headers(secret, monkeypatch):
    store = SupabaseObjectStore(Settings(supabase_url="https://project.supabase.co", supabase_key=secret))
    ref = StorageRef(bucket="documents", key="owner/document/original.pdf")
    calls = []

    @contextmanager
    def stream(method, url, **kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        calls.append((method, kwargs["headers"]))
        response = httpx.Response(200, stream=TrackingStream([b"%PDF-fixture"]), request=httpx.Request(method, url))
        try:
            yield response
        finally:
            response.close()

    def post(url, **kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        calls.append(("POST", kwargs["headers"]))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(httpx, "post", post)
    assert store.get(ref, 100) == b"%PDF-fixture"
    store.put(ref, b"%PDF-fixture", "application/pdf")
    assert [method for method, _ in calls] == ["GET", "POST"]
    for _, headers in calls:
        assert headers["apikey"] == secret
        if secret.startswith("sb_secret_"):
            assert "Authorization" not in headers
        else:
            assert headers["Authorization"] == f"Bearer {secret}"


@pytest.mark.parametrize("maximum", [0, 4, READ_CHUNK_SIZE, READ_CHUNK_SIZE + 1])
@pytest.mark.parametrize("declared", [False, True])
def test_valid_download_exact_limit_with_or_without_content_length_is_closed(monkeypatch, maximum, declared):
    body = b"x" * maximum
    headers = [("Content-Length", str(maximum))] if declared else []
    store, ref, stream, responses = download_fixture(monkeypatch, [body[:2], body[2:]], headers)
    assert store.get(ref, maximum) == body
    assert stream.closed and responses[0].is_closed


@pytest.mark.parametrize("encoding", ["identity", "IDENTITY"])
def test_identity_encoding_is_accepted_without_decoding(monkeypatch, encoding):
    store, ref, stream, _ = download_fixture(monkeypatch, [b"abcd"], [("Content-Encoding", encoding)])
    assert store.get(ref, 4) == b"abcd"
    assert stream.closed


def test_declared_oversize_is_rejected_without_reading_the_stream(monkeypatch):
    store, ref, stream, responses = download_fixture(monkeypatch, [b"PRIVATE-FIXTURE"], [("Content-Length", "5")])
    with pytest.raises(EngineError) as error:
        store.get(ref, 4)
    assert error.value.code == "artifact_too_large" and error.value.status == 413
    assert stream.reads == 0 and stream.closed and responses[0].is_closed
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("declared", [None, "65539"])
def test_stream_oversize_is_rejected_before_retained_buffer_growth(monkeypatch, declared):
    maximum = READ_CHUNK_SIZE + 1
    headers = [] if declared is None else [("Content-Length", declared)]
    store, ref, stream, responses = download_fixture(monkeypatch, [b"x" * READ_CHUNK_SIZE, b"yz"], headers)
    sizes = []
    original = storage_module.append_chunk

    def observed(buffer, chunk, maximum, declared):
        before = len(buffer)
        try:
            original(buffer, chunk, maximum, declared)
        finally:
            sizes.append((before, len(buffer), len(chunk)))

    monkeypatch.setattr(storage_module, "append_chunk", observed)
    with pytest.raises(EngineError) as error:
        store.get(ref, maximum)
    assert error.value.code == "artifact_too_large" and error.value.status == 413
    if declared is None:
        assert sizes == [(0, READ_CHUNK_SIZE, READ_CHUNK_SIZE), (READ_CHUNK_SIZE, READ_CHUNK_SIZE, 2)]
    else:
        assert sizes == []  # Oversized declaration fails even earlier.
    assert stream.closed and responses[0].is_closed


def test_large_raw_transport_chunk_is_consumed_in_bounded_pieces(monkeypatch):
    body = b"x" * (2 * READ_CHUNK_SIZE + 7)
    store, ref, stream, _ = download_fixture(monkeypatch, [body])
    chunks = []
    original = storage_module.append_chunk

    def observed(buffer, chunk, maximum, declared):
        chunks.append(len(chunk))
        original(buffer, chunk, maximum, declared)

    monkeypatch.setattr(storage_module, "append_chunk", observed)
    assert store.get(ref, len(body)) == body
    assert chunks == [READ_CHUNK_SIZE, READ_CHUNK_SIZE, 7]
    assert stream.closed


@pytest.mark.parametrize("declared", ["-1", "+4", "1.5", "NaN", "", "1, 1", "9" * 1000])
def test_malformed_content_length_has_safe_error_and_no_body_read(monkeypatch, declared):
    store, ref, stream, responses = download_fixture(monkeypatch, [b"PRIVATE-FIXTURE"], [("Content-Length", declared)])
    with pytest.raises(EngineError) as error:
        store.get(ref, 100)
    assert error.value.code == "storage_unavailable" and error.value.status == 502
    assert stream.reads == 0 and stream.closed and responses[0].is_closed
    assert "PRIVATE" not in str(error.value)
    if declared:
        assert declared not in error.value.message


def test_duplicate_content_length_is_rejected_without_reading(monkeypatch):
    store, ref, stream, _ = download_fixture(monkeypatch, [b"abcd"], [("Content-Length", "4"), ("content-length", "4")])
    with pytest.raises(EngineError) as error:
        store.get(ref, 100)
    assert error.value.code == "storage_unavailable"
    assert stream.reads == 0 and stream.closed


@pytest.mark.parametrize("declared", ["0", "3", "5"])
def test_misleading_content_length_rejects_extra_or_truncated_body(monkeypatch, declared):
    store, ref, stream, responses = download_fixture(monkeypatch, [b"abcd"], [("Content-Length", declared)])
    with pytest.raises(EngineError) as error:
        store.get(ref, 100)
    assert error.value.code == "storage_unavailable" and error.value.status == 502
    assert stream.closed and responses[0].is_closed


@pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "identity, gzip", "", "PRIVATE-ENCODING"])
def test_unexpected_encoding_is_rejected_before_read_or_decoder(monkeypatch, encoding):
    store, ref, stream, responses = download_fixture(monkeypatch, [b"not valid compressed data"], [("Content-Encoding", encoding)])
    with pytest.raises(EngineError) as error:
        store.get(ref, 100)
    assert error.value.code == "storage_unavailable" and error.value.status == 502
    assert stream.reads == 0 and stream.closed and responses[0].is_closed
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("failure", [httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError])
def test_interrupted_download_closes_response_and_suppresses_transport_details(monkeypatch, failure):
    store, ref, stream, responses = download_fixture(monkeypatch, [b"ab", failure("PRIVATE-TRANSPORT-DETAILS")])
    with pytest.raises(EngineError) as error:
        store.get(ref, 100)
    assert error.value.code == "storage_unavailable" and error.value.retryable
    assert "PRIVATE" not in str(error.value)
    assert stream.closed and responses[0].is_closed


def test_cancellation_propagates_after_closing_download(monkeypatch):
    class DownloadCancelled(BaseException):
        pass

    store, ref, stream, responses = download_fixture(monkeypatch, [b"ab", DownloadCancelled()])
    with pytest.raises(DownloadCancelled):
        store.get(ref, 100)
    assert stream.closed and responses[0].is_closed


@pytest.mark.parametrize("status,code", [(404, "artifact_not_found"), (302, "storage_unavailable"), (503, "storage_unavailable")])
def test_unsuccessful_status_does_not_read_body_and_closes_response(monkeypatch, status, code):
    store, ref, stream, responses = download_fixture(monkeypatch, [b"PRIVATE-ERROR-BODY"], status=status)
    with pytest.raises(EngineError) as error:
        store.get(ref, 100)
    assert error.value.code == code
    assert stream.reads == 0 and stream.closed and responses[0].is_closed
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("corrupt", ["image", "vectors"])
def test_real_storage_reader_preserves_engine_artifact_checksum_rejection(setup_engine, monkeypatch, corrupt):
    """Real renderer/FAISS with explicit synthetic embeddings and HTTP objects only."""
    engine, memory, _, build = setup_engine
    built = engine.build(build)
    query = RetrieveRequest(owner_id=OWNER, indexes=[built.index], query="fixture mechanics", top_k=1)
    hit = engine.retrieve(query).hits[0]
    streams = []

    @contextmanager
    def stream(method, url, **kwargs):
        assert kwargs["headers"]["Accept-Encoding"] == "identity"
        bucket, key = unquote(urlsplit(url).path).split("/object/", 1)[1].split("/", 1)
        body = memory.data[(bucket, key)]
        if (corrupt == "image" and (bucket, key) == (hit.image.bucket, hit.image.key)) or (corrupt == "vectors" and key.endswith("/index.faiss")):
            body = b"corrupt explicit artifact fixture"
        raw = TrackingStream([body])
        streams.append(raw)
        response = httpx.Response(200, headers={"Content-Length": str(len(body))}, stream=raw, request=httpx.Request(method, url))
        try:
            yield response
        finally:
            response.close()

    monkeypatch.setattr(httpx, "stream", stream)
    engine.store = SupabaseObjectStore(replace(engine.settings, supabase_url="https://project.supabase.co", supabase_key="sb_secret_fixture-server-key"))
    with pytest.raises(EngineError) as error:
        engine.source_bytes(OWNER, hit) if corrupt == "image" else engine.retrieve(query)
    assert error.value.code == "artifact_checksum_mismatch"
    assert streams and all(raw.closed for raw in streams)


@pytest.mark.parametrize("status", [200, 409, 503])
def test_storage_put_closes_response_on_success_conflict_or_failure(monkeypatch, status):
    store = SupabaseObjectStore(Settings(supabase_url="https://project.supabase.co", supabase_key="sb_secret_fixture-server-key"))
    ref = StorageRef(bucket="documents", key="owner/document/original.pdf")
    raw = TrackingStream([b"unused fixture reply"])
    response = httpx.Response(status, stream=raw, request=httpx.Request("POST", store._url(ref)))
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: response)
    if status == 409:
        monkeypatch.setattr(store, "get", lambda *args: b"different fixture object")
    if status == 200:
        store.put(ref, b"fixture", "application/pdf")
    else:
        with pytest.raises(EngineError) as error:
            store.put(ref, b"fixture", "application/pdf")
        assert error.value.code == ("artifact_conflict" if status == 409 else "storage_unavailable")
    assert raw.closed and response.is_closed


def test_secret_env_alias_precedence_and_legacy_fallback(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "fixture-legacy-service-role-jwt")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_fixture-server-key")
    assert Settings.from_env().supabase_key == "sb_secret_fixture-server-key"
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "")
    assert Settings.from_env().supabase_key == "fixture-legacy-service-role-jwt"


@pytest.mark.parametrize("key", ["", "REPLACE_WITH_SERVER_KEY", "sb_publishable_fixture-public-key"])
def test_missing_or_public_storage_credentials_fail_before_network(key, monkeypatch):
    store = SupabaseObjectStore(Settings(supabase_url="https://project.supabase.co", supabase_key=key))
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: pytest.fail("unauthorized storage request"))
    with pytest.raises(EngineError) as error:
        store.put(StorageRef(bucket="documents", key="owner/document/original.pdf"), b"fixture", "application/pdf")
    assert error.value.code == "configuration_missing"
