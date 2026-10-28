"""Real PDF rasterization and FAISS tests with an explicitly fake embedding adapter.

These tests prove orchestration/integrity, not Qwen inference or semantic retrieval.
"""
from dataclasses import replace
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from uuid import UUID, uuid4

import numpy as np
import pytest

from pixelrag_ai.config import Settings
from pixelrag_ai.embedding import OfficialPixelRAGEmbedder
from pixelrag_ai.engine import VisualEngine, checked_vectors, digest, encode_json
from pixelrag_ai.errors import EngineError
from pixelrag_ai.models import BuildRequest, IndexRef, RetrieveRequest, StorageRef
import pixelrag_ai.engine as engine_module

OWNER = UUID("00000000-0000-4000-8000-000000000001")
DOCUMENT = UUID("10000000-0000-4000-8000-000000000001")
VERSION = UUID("20000000-0000-4000-8000-000000000001")


class MemoryStore:
    """Test double; never selected by runtime configuration."""
    def __init__(self):
        self.data = {}

    def get(self, ref, max_bytes):
        key = (ref.bucket, ref.key)
        if key not in self.data:
            raise EngineError("artifact_not_found", "Not found", 404)
        value = self.data[key]
        if len(value) > max_bytes:
            raise EngineError("artifact_too_large", "Too large", 413)
        return value

    def put(self, ref, data, content_type):
        key = (ref.bucket, ref.key)
        if key in self.data and self.data[key] != data:
            raise EngineError("artifact_conflict", "Conflict", 409)
        self.data[key] = data


class FakeEmbedder:
    """Deterministic one-hot vectors for test mechanics ONLY; no visual semantics."""
    def __init__(self):
        self.calls = 0

    def images(self, paths):
        self.calls += 1
        vectors = np.zeros((len(paths), 2048), dtype=np.float32)
        for number in range(len(paths)):
            vectors[number, number] = 1
        return vectors

    def query(self, text):
        vector = np.zeros((1, 2048), dtype=np.float32)
        vector[0, 0] = 1
        return vector


def pdf_bytes(pages=2, encrypted=False, width=300, height=300):
    # Match production isolation: importing PyMuPDF and FAISS into the same process
    # triggers SWIG vector proxy collisions on Windows. Rendering is a subprocess.
    script = """
import base64, pymupdf, sys
with pymupdf.open() as pdf:
    for number in range(int(sys.argv[1])):
        page = pdf.new_page(width=int(sys.argv[3]), height=int(sys.argv[4]))
        page.insert_text((20,30), f'Parser fixture page {number+1}; not handwritten')
        page.draw_circle((100,100),20)
    data = pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,owner_pw='fixture',user_pw='fixture') if sys.argv[2]=='True' else pdf.tobytes()
    print(base64.b64encode(data).decode())
"""
    return base64.b64decode(subprocess.check_output([sys.executable, "-c", script, str(pages), str(encrypted), str(width), str(height)], timeout=20))


@pytest.fixture
def setup_engine(tmp_path):
    settings = Settings(service_token="test-only-internal-token-with-32-characters", model_revision="a" * 40, work_dir=tmp_path)
    store, embedder = MemoryStore(), FakeEmbedder()
    engine = VisualEngine(settings, store, embedder)
    pdf = pdf_bytes()
    source = StorageRef(bucket="documents", key=f"{OWNER}/{DOCUMENT}/original.pdf")
    store.put(source, pdf, "application/pdf")
    request = BuildRequest(owner_id=OWNER, document_id=DOCUMENT, index_version=VERSION, source=source, sha256=digest(pdf))
    return engine, store, embedder, request


def test_real_pdf_render_and_faiss_roundtrip_with_fake_embeddings(setup_engine):
    engine, store, embedder, request = setup_engine
    built = engine.build(request)
    assert [page.page_number for page in built.pages] == [1, 2]
    assert built.pages[0].width > 300
    image = store.get(built.pages[0].image, 21_000_000)
    assert image.startswith(b"\x89PNG")
    manifest = json.loads(store.get(built.manifest, 2_000_000))
    assert manifest["source_sha256"] == request.sha256
    assert manifest["vectors"]["count"] == 2
    assert manifest["pages"][0]["image_sha256"] == hashlib.sha256(image).hexdigest()
    hits = engine.retrieve(RetrieveRequest(owner_id=OWNER, indexes=[built.index], query="mechanics test", top_k=2)).hits
    assert [hit.page_number for hit in hits] == [1, 2]
    assert hits[0].score == pytest.approx(1)
    assert hits[1].score == pytest.approx(0)
    assert engine.source_bytes(OWNER, hits[0]) == image
    assert not list(engine.settings.work_dir.iterdir())


def test_same_version_build_replays_verified_immutable_manifest(setup_engine):
    engine, store, embedder, request = setup_engine
    first, second = engine.build(request), engine.build(request)
    assert first == second
    assert embedder.calls == 1


def test_rebuild_new_version_preserves_source_page_ids(setup_engine):
    engine, store, embedder, request = setup_engine
    first = engine.build(request)
    second = engine.build(request.model_copy(update={"index_version": uuid4()}))
    assert [page.id for page in first.pages] == [page.id for page in second.pages]


def test_source_owner_prefix_is_mandatory(setup_engine):
    engine, store, embedder, request = setup_engine
    bad = request.model_copy(update={"source": StorageRef(bucket="documents", key=f"{uuid4()}/{DOCUMENT}/original.pdf")})
    with pytest.raises(EngineError, match="does not belong"):
        engine.build(bad)
    assert embedder.calls == 0


def test_invalid_pdf_hash_never_calls_embedder(setup_engine):
    engine, store, embedder, request = setup_engine
    with pytest.raises(EngineError, match="checksum"):
        engine.build(request.model_copy(update={"sha256": "b" * 64}))
    assert embedder.calls == 0


@pytest.mark.parametrize("pdf,settings_update", [(pdf_bytes(encrypted=True), {}), (pdf_bytes(pages=2), {"max_pages": 1}), (pdf_bytes(width=3000, height=3000), {"max_page_pixels": 1_000_000})])
def test_real_renderer_rejects_encryption_page_and_pixel_limits(setup_engine, pdf, settings_update):
    engine, store, embedder, request = setup_engine
    store.data[(request.source.bucket, request.source.key)] = pdf
    engine.settings = replace(engine.settings, **settings_update)
    with pytest.raises(EngineError, match="corrupt, encrypted or exceeds"):
        engine.build(request.model_copy(update={"sha256": digest(pdf)}))
    assert embedder.calls == 0


def test_foreign_owner_cannot_load_document_index(setup_engine):
    engine, store, embedder, request = setup_engine
    built = engine.build(request)
    with pytest.raises(EngineError) as error:
        engine.retrieve(RetrieveRequest(owner_id=uuid4(), indexes=[built.index], query="test", top_k=1))
    assert error.value.status == 404


def test_index_artifact_checksum_failure_is_rejected(setup_engine):
    engine, store, embedder, request = setup_engine
    built = engine.build(request)
    manifest = json.loads(store.get(built.manifest, 2_000_000))
    store.data[("retrieval-artifacts", manifest["vectors"]["key"])] = b"corrupted"
    with pytest.raises(EngineError, match="integrity"):
        engine.retrieve(RetrieveRequest(owner_id=OWNER, indexes=[built.index], query="test", top_k=1))


def test_pipeline_mismatch_rejected(setup_engine):
    engine, store, embedder, request = setup_engine
    wrong = IndexRef(document_id=DOCUMENT, index_version=VERSION, pipeline_fingerprint="wrong")
    with pytest.raises(EngineError, match="incompatible"):
        engine.retrieve(RetrieveRequest(owner_id=OWNER, indexes=[wrong], query="test", top_k=1))


@pytest.mark.parametrize("matrix", [np.zeros((1, 2048)), np.full((1, 2048), np.nan), np.ones((2, 2048)), np.ones((1, 4))])
def test_invalid_embeddings_rejected(matrix):
    with pytest.raises(EngineError):
        checked_vectors(matrix, 1, 2048)


def test_source_image_checksum_and_page_identity_verified(setup_engine):
    engine, store, embedder, request = setup_engine
    built = engine.build(request)
    hit = engine.retrieve(RetrieveRequest(owner_id=OWNER, indexes=[built.index], query="test", top_k=1)).hits[0]
    with pytest.raises(EngineError, match="does not match"):
        engine.source_bytes(OWNER, hit.model_copy(update={"page_number": 2}))
    store.data[(hit.image.bucket, hit.image.key)] = b"bad-image"
    with pytest.raises(EngineError, match="integrity"):
        engine.source_bytes(OWNER, hit)


def test_real_embedding_adapter_fails_closed_without_pinned_model(tmp_path):
    embedder = OfficialPixelRAGEmbedder(Settings(model_path=str(tmp_path), model_revision="REPLACE_WITH_REVISION"))
    with pytest.raises(EngineError, match="pinned local model"):
        embedder.query("No fake inference")


def test_expired_build_cannot_upload_after_slow_compute(setup_engine, monkeypatch):
    engine, store, embedder, request = setup_engine
    clock = [0.0]
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    real_images = embedder.images
    def slow_images(paths):
        result = real_images(paths)
        clock[0] = 4000.0
        return result
    embedder.images = slow_images
    with pytest.raises(EngineError) as error:
        engine.build(request)
    assert error.value.code == "build_timeout"
    assert list(store.data) == [(request.source.bucket, request.source.key)]


def test_build_checks_deadline_before_each_artifact_upload(setup_engine, monkeypatch):
    engine, store, embedder, request = setup_engine
    clock = [0.0]
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    real_put = store.put
    def delayed_put(ref, data, content_type):
        real_put(ref, data, content_type)
        clock[0] = 4000.0
    store.put = delayed_put
    with pytest.raises(EngineError) as error:
        engine.build(request)
    assert error.value.code == "build_timeout"
    assert all(bucket != "page-images" and not key.endswith("manifest.json") for bucket, key in store.data)
