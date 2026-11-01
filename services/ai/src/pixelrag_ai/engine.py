import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from uuid import UUID, uuid4, uuid5

import faiss
import numpy as np

from .config import DOCUMENT_INSTRUCTION, QUERY_INSTRUCTION, UPSTREAM_REVISION, Settings
from .embedding import Embedder
from .errors import EngineError
from .models import BuildRequest, BuildResponse, IndexRef, Page, RetrievedPage, RetrieveRequest, RetrieveResponse, StorageRef
from .storage import ObjectStore


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def checked_vectors(value: np.ndarray, count: int, dimension: int | None = None) -> np.ndarray:
    try:
        matrix = np.asarray(value, dtype=np.float32)
    except (TypeError, ValueError, OverflowError) as exc:
        raise EngineError("invalid_embeddings", "Embedding values must be numeric.") from exc
    if matrix.ndim != 2 or matrix.shape[0] != count or matrix.shape[1] < 1 or (dimension and matrix.shape[1] != dimension) or not np.isfinite(matrix).all():
        raise EngineError("invalid_embeddings", "Embedding dimensions or coverage are invalid.")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or np.any(norms <= 1e-8):
        raise EngineError("invalid_embeddings", "Embedding vectors must be finite and nonzero.")
    return np.ascontiguousarray(matrix / norms, dtype=np.float32)


def _manifest_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate manifest key")
        result[key] = value
    return result


def _sha256(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


class VisualEngine:
    def __init__(self, settings: Settings, store: ObjectStore, embedder: Embedder):
        self.settings, self.store, self.embedder = settings, store, embedder
        self._build_lock = threading.Lock()
        self.profile = {
            "adapter": "pixelrag-ai-direct-gpu-v1",
            "upstream_revision": UPSTREAM_REVISION,
            "model": "Qwen/Qwen3-VL-Embedding-2B",
            "model_revision": settings.model_revision,
            "device": settings.device,
            "document_instruction": DOCUMENT_INSTRUCTION,
            "query_instruction": QUERY_INSTRUCTION,
            "pooling": "last-non-padding-token-l2",
            "dimension": 2048,
            "renderer": "PyMuPDF-1.27.2.3",
            "dpi": settings.dpi,
            "index": "faiss-IndexFlatIP",
            "image_width_clamp": 875,
        }
        self.fingerprint = digest(encode_json(self.profile))

    @staticmethod
    def _prefix(owner: UUID, document: UUID, version: UUID) -> str:
        return f"{owner}/{document}/{version}"

    def manifest_ref(self, owner: UUID, index: IndexRef) -> StorageRef:
        return StorageRef(bucket="retrieval-artifacts", key=f"{self._prefix(owner, index.document_id, index.index_version)}/manifest.json")

    def load_manifest(self, owner: UUID, index: IndexRef) -> dict:
        raw = self.store.get(self.manifest_ref(owner, index), 2_000_000)
        try:
            manifest = json.loads(raw, object_pairs_hook=_manifest_object)
            if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
                raise ValueError("manifest version")
            if manifest["owner_id"] != str(owner) or manifest["index"] != index.model_dump(mode="json") or manifest["profile"] != self.profile:
                raise ValueError("identity")
            pages = manifest["pages"]
            vectors = manifest["vectors"]
            if (not isinstance(pages, list) or not 1 <= len(pages) <= self.settings.max_pages
                    or type(vectors["count"]) is not int or vectors["count"] != len(pages)
                    or not _sha256(manifest["source_sha256"]) or not _sha256(vectors["sha256"])):
                raise ValueError("coverage")
            for number, value in enumerate(pages, start=1):
                if (not isinstance(value, dict)
                        or any(type(value[field]) is not int for field in ("page_number", "width", "height"))
                        or value["width"] * value["height"] > self.settings.max_page_pixels):
                    raise ValueError("page integer metadata or pixel limit")
                page = Page.model_validate({key: value[key] for key in Page.model_fields})
                if page.document_id != index.document_id or page.id != uuid5(index.document_id, f"page:{number}") or page.page_number != number:
                    raise ValueError("page identity")
                if page.image != StorageRef(bucket="page-images", key=f"{owner}/{index.document_id}/{page.id}.png"):
                    raise ValueError("image path")
                if not _sha256(value["image_sha256"]):
                    raise ValueError("image digest")
            expected_key = f"{self._prefix(owner, index.document_id, index.index_version)}/index.faiss"
            if (vectors["key"] != expected_key or type(vectors["dimension"]) is not int
                    or vectors["dimension"] != 2048):
                raise ValueError("index identity")
            return manifest
        except (KeyError, TypeError, ValueError) as exc:
            raise EngineError("invalid_manifest", "Private index manifest is invalid or incompatible.", 409) from exc

    def _load_index(self, manifest: dict):
        metadata = manifest["vectors"]
        data = self.store.get(StorageRef(bucket="retrieval-artifacts", key=metadata["key"]), 10_000_000)
        if digest(data) != metadata["sha256"]:
            raise EngineError("artifact_checksum_mismatch", "Index artifact integrity check failed.")
        try:
            index = faiss.deserialize_index(np.frombuffer(data, dtype=np.uint8))
            if not isinstance(index, faiss.IndexFlatIP) or index.ntotal != metadata["count"] or index.d != metadata["dimension"]:
                raise ValueError("index shape")
            # These are only service-created artifacts with checked checksum, not uploads.
            vectors = index.reconstruct_n(0, index.ntotal)
            checked_vectors(vectors, index.ntotal, index.d)
            # Do not silently normalize a copy while searching the unnormalized index.
            # Persisted IndexFlatIP rows must already represent cosine similarity.
            if not np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-4, rtol=0):
                raise ValueError("index normalization")
            return index
        except (RuntimeError, ValueError, EngineError) as exc:
            raise EngineError("invalid_index", "Private index content is invalid.") from exc

    def build(self, request: BuildRequest) -> BuildResponse:
        deadline = time.monotonic() + self.settings.build_timeout

        def check_deadline() -> None:
            if time.monotonic() >= deadline:
                raise EngineError("build_timeout", "Visual indexing exceeded its deadline.", 504)

        def put(ref: StorageRef, data: bytes, content_type: str) -> None:
            # Expired native compute must not initiate new artifact uploads.
            # An already in-flight remote write can finish later; physical orphan
            # reconciliation remains necessary even after delayed cleanup.
            check_deadline()
            self.store.put(ref, data, content_type)

        expected_source = StorageRef(bucket="documents", key=f"{request.owner_id}/{request.document_id}/original.pdf")
        if request.source != expected_source:
            raise EngineError("invalid_source", "Source object does not belong to the requested document.", 422)
        index_ref = IndexRef(document_id=request.document_id, index_version=request.index_version, pipeline_fingerprint=self.fingerprint)
        with self._build_lock:
            check_deadline()
            # Retry only a fully published manifest for this exact immutable version.
            try:
                existing = self.load_manifest(request.owner_id, index_ref)
            except EngineError as exc:
                if exc.code != "artifact_not_found":
                    raise
            else:
                if existing["source_sha256"] != request.sha256:
                    raise EngineError("artifact_conflict", "Index source hash does not match.", 409)
                self._load_index(existing)
                for page in existing["pages"]:
                    if digest(self.store.get(StorageRef.model_validate(page["image"]), 20_971_520)) != page["image_sha256"]:
                        raise EngineError("artifact_checksum_mismatch", "Page artifact integrity check failed.")
                check_deadline()
                return self._build_response(index_ref, existing)
            pdf = self.store.get(request.source, self.settings.max_upload_bytes)
            if digest(pdf) != request.sha256 or not pdf.startswith(b"%PDF-"):
                raise EngineError("invalid_pdf", "PDF checksum or file signature is invalid.", 422)
            self.settings.work_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="build-", dir=self.settings.work_dir) as scratch:
                directory = Path(scratch)
                pdf_path, rendered = directory / "source.pdf", directory / "pages"
                pdf_path.write_bytes(pdf)
                command = [sys.executable, "-m", "pixelrag_ai.render_worker", str(pdf_path), str(rendered), str(self.settings.max_pages), str(self.settings.max_page_pixels), str(self.settings.dpi), str(self.settings.max_render_bytes)]
                try:
                    subprocess.run(command, check=True, timeout=self.settings.render_timeout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    rendered_pages = json.loads((rendered / "render.json").read_text(encoding="utf-8"))
                except subprocess.TimeoutExpired as exc:
                    raise EngineError("render_timeout", "PDF rendering exceeded its deadline.", 504) from exc
                except (subprocess.CalledProcessError, ValueError, OSError) as exc:
                    raise EngineError("pdf_render_failed", "PDF is corrupt, encrypted or exceeds rendering limits.", 422) from exc
                if not 1 <= len(rendered_pages) <= self.settings.max_pages:
                    raise EngineError("invalid_manifest", "PDF rendering did not produce complete pages.")
                paths = [rendered / page["filename"] for page in rendered_pages]
                vectors = checked_vectors(self.embedder.images(paths), len(paths), 2048)
                check_deadline()
                index = faiss.IndexFlatIP(vectors.shape[1])
                index.add(vectors)
                index_bytes = faiss.serialize_index(index).tobytes()
                artifact_key = f"{self._prefix(request.owner_id, request.document_id, request.index_version)}/index.faiss"
                put(StorageRef(bucket="retrieval-artifacts", key=artifact_key), index_bytes, "application/octet-stream")
                pages = []
                for number, (metadata, path) in enumerate(zip(rendered_pages, paths, strict=True), start=1):
                    page_id = uuid5(request.document_id, f"page:{number}")
                    image_ref = StorageRef(bucket="page-images", key=f"{request.owner_id}/{request.document_id}/{page_id}.png")
                    image = path.read_bytes()
                    if len(image) > 20_971_520:
                        raise EngineError("page_too_large", "Rendered source page exceeds storage limit.", 422)
                    put(image_ref, image, "image/png")
                    page = Page(id=page_id, document_id=request.document_id, page_number=number, width=metadata["width"], height=metadata["height"], image=image_ref)
                    pages.append(page.model_dump(mode="json") | {"image_sha256": digest(image)})
                manifest = {
                    "schema_version": 1,
                    "owner_id": str(request.owner_id),
                    "source_sha256": request.sha256,
                    "index": index_ref.model_dump(mode="json"),
                    "profile": self.profile,
                    "pages": pages,
                    "vectors": {"count": len(pages), "dimension": 2048, "key": artifact_key, "sha256": digest(index_bytes)},
                }
                # Manifest is uploaded last. Only the backend may publish DB readiness.
                put(self.manifest_ref(request.owner_id, index_ref), encode_json(manifest), "application/json")
                check_deadline()
                return self._build_response(index_ref, manifest)

    def _build_response(self, index: IndexRef, manifest: dict) -> BuildResponse:
        return BuildResponse(index=index, pages=[Page.model_validate({key: page[key] for key in Page.model_fields}) for page in manifest["pages"]], manifest=self.manifest_ref(UUID(manifest["owner_id"]), index))

    def retrieve(self, request: RetrieveRequest) -> RetrieveResponse:
        if any(index.pipeline_fingerprint != self.fingerprint for index in request.indexes):
            raise EngineError("pipeline_mismatch", "Selected index uses an incompatible embedding pipeline.", 409)
        query = checked_vectors(self.embedder.query(request.query), 1, 2048)
        candidates = []
        for index_ref in request.indexes:
            manifest = self.load_manifest(request.owner_id, index_ref)
            index = self._load_index(manifest)
            scores, positions = index.search(query, min(request.top_k, index.ntotal))
            for score, position in zip(scores[0], positions[0], strict=True):
                if position >= 0:
                    # Unit float32 dot products can exceed one by a few ulps.
                    candidates.append((float(np.clip(score, -1.0, 1.0)), manifest["pages"][int(position)], index_ref))
        candidates.sort(key=lambda item: (-item[0], item[1]["id"]))
        hits = []
        for rank, (score, page, index) in enumerate(candidates[: request.top_k], start=1):
            hits.append(RetrievedPage(id=uuid4(), document_id=index.document_id, page_id=page["id"], page_number=page["page_number"], rank=rank, index_version=index.index_version, image=page["image"], score=score))
        return RetrieveResponse(hits=hits)

    def source_bytes(self, owner: UUID, source: RetrievedPage) -> bytes:
        index = IndexRef(document_id=source.document_id, index_version=source.index_version, pipeline_fingerprint=self.fingerprint)
        manifest = self.load_manifest(owner, index)
        page = next((page for page in manifest["pages"] if page["id"] == str(source.page_id)), None)
        if page is None or page["page_number"] != source.page_number or page["image"] != source.image.model_dump(mode="json"):
            raise EngineError("invalid_source", "Answer source does not match the authorized page.", 422)
        data = self.store.get(source.image, 20_971_520)
        if digest(data) != page["image_sha256"]:
            raise EngineError("artifact_checksum_mismatch", "Source image integrity check failed.")
        return data
