"""Offline deployment checks; optional real model load and local image/query inference."""

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import sys
import time

import numpy as np

from .config import Settings, UPSTREAM_REVISION
from .embedding import OfficialPixelRAGEmbedder, read_embedding_image
from .errors import EngineError
from .model_snapshot import SnapshotError, model_pin, verify_snapshot

CANDIDATE_LOCK_SHA256 = "a1779cec39123e5dc30f424b9e059095016d1e896d51482ff4ec7b78e2ec512f"
L4_PROFILES = {
    CANDIDATE_LOCK_SHA256: "cu130-py312-l4-candidate",
    "77fd613d20e842f16ddf4874a6dfe28d8eb7fc956c246827bf054388730709b2": "cu130-py312-l4-requalification",
}


def _vectors(value: np.ndarray, count: int) -> None:
    if (
        value.shape != (count, 2048)
        or not np.isfinite(value).all()
        or not np.allclose(np.linalg.norm(value, axis=1), 1, atol=0.01)
    ):
        raise EngineError("invalid_embedding_output", "Embedding smoke validation failed.", 503)


def _candidate_requirements(lock: Path) -> tuple[str, dict[str, str]]:
    if lock.is_symlink() or not lock.is_file() or not 0 < lock.stat().st_size <= 1_000_000:
        raise EngineError("invalid_candidate_lock", "Use the reviewed Python 3.12 GPU candidate lock.", 503)
    data = lock.read_bytes()
    identity = hashlib.sha256(data).hexdigest()
    if identity not in L4_PROFILES:
        raise EngineError("invalid_candidate_lock", "Use the reviewed Python 3.12 GPU candidate lock.", 503)
    return identity, dict(re.findall(r"(?m)^([a-zA-Z0-9_-]+)==([^\s]+)", data.decode("utf-8")))


def _gpu_target(torch, cuda_version: str, *, candidate: bool) -> tuple[int, int]:
    if torch.version.cuda != cuda_version or not torch.cuda.is_available():
        raise EngineError("gpu_unavailable", "The reviewed CUDA runtime is required.", 503)
    capability = torch.cuda.get_device_capability(0)
    if (capability[0] < 8 or not torch.cuda.is_bf16_supported(including_emulation=False)):
        raise EngineError("gpu_unavailable", "A CUDA device with native BF16 support is required.", 503)
    if candidate and (capability != (8, 9) or torch.cuda.get_device_name(0) not in ("NVIDIA L4", "L4")):
        raise EngineError("gpu_target_mismatch", "This candidate probe targets an NVIDIA L4.", 503)
    return capability


def _l4_kernel(torch) -> None:
    with torch.inference_mode():
        sample = torch.ones((16, 16), device="cuda:0", dtype=torch.bfloat16)
        product = sample @ sample
        if product.dtype != torch.bfloat16 or not (product == 16).all().item():
            raise EngineError("bf16_kernel_failed", "The native BF16 test failed.", 503)
    torch.cuda.synchronize(0)


def check(model_path: Path, *, load_model: bool = False, image: Path | None = None,
          candidate_lock: Path | None = None) -> dict:
    if image is not None:
        try:
            if image.is_symlink() or not image.is_file() or not 0 < image.stat().st_size <= 52_428_800:
                raise ValueError("image outside byte limit")
            with read_embedding_image(image, 25_000_000):
                pass
        except (ValueError, OSError, EngineError) as exc:
            raise EngineError("invalid_smoke_image", "Use a bounded local PNG or JPEG page image.", 503) from exc
    result = verify_snapshot(model_path)
    expected = {
        "torch": "2.9.1+cu129", "torchvision": "0.24.1+cu129",
        "transformers": "4.57.1", "faiss-cpu": "1.11.0",
    }
    candidate_sha = None
    if candidate_lock is not None:
        if sys.platform != "linux" or platform.machine() != "x86_64" or sys.version_info[:2] != (3, 12):
            raise EngineError("gpu_target_mismatch", "Use Linux x86-64 and Python 3.12 for the L4 candidate.", 503)
        candidate_sha, expected = _candidate_requirements(candidate_lock)
    candidate = candidate_sha is not None
    for package, version in expected.items():
        if importlib.metadata.version(package) != version:
            raise EngineError("embedding_dependency_mismatch", "Install the reviewed GPU dependency lock.", 503)
    direct = json.loads(importlib.metadata.distribution("pixelrag").read_text("direct_url.json") or "{}")
    if direct.get("vcs_info", {}).get("commit_id") != UPSTREAM_REVISION:
        raise EngineError("upstream_revision_mismatch", "Install the reviewed PixelRAG source revision.", 503)
    import torch
    cuda_version = "13.0" if candidate else "12.9"
    capability = _gpu_target(torch, cuda_version, candidate=candidate)
    result.update(cuda=True, bf16=True, cuda_version=cuda_version, compute_capability=list(capability),
                  profile=L4_PROFILES[candidate_sha] if candidate_sha is not None else "cu129-py312",
                  model_loaded=False, image_query_smoke=False)
    if candidate:
        _l4_kernel(torch)
        free, total = torch.cuda.mem_get_info(0)
        result["dependency_lock_sha256"] = candidate_sha
        result.update(device_name=torch.cuda.get_device_name(0), bf16_kernel_verified=True,
                      free_before_model_bytes=free, total_device_bytes=total, timings_seconds={})
        torch.cuda.reset_peak_memory_stats(0)
    if load_model or image is not None:
        settings = Settings(model_path=str(model_path.resolve()), model_revision=model_pin()["revision"])
        embedder = OfficialPixelRAGEmbedder(settings)
        started = time.perf_counter()
        embedder._load()
        if candidate:
            torch.cuda.synchronize(0)
            result["timings_seconds"]["model_load"] = round(time.perf_counter() - started, 6)
        result["model_loaded"] = True
        if image is not None:
            started = time.perf_counter()
            images = embedder.images([image.resolve()])
            if candidate:
                torch.cuda.synchronize(0)
                result["timings_seconds"]["image_embedding"] = round(time.perf_counter() - started, 6)
            started = time.perf_counter()
            query = embedder.query("Retrieve images relevant to the diagram on this page.")
            if candidate:
                torch.cuda.synchronize(0)
                result["timings_seconds"]["query_embedding"] = round(time.perf_counter() - started, 6)
            _vectors(images, 1)
            _vectors(query, 1)
            import faiss
            index = faiss.IndexFlatIP(2048)
            index.add(images)
            restored = faiss.deserialize_index(faiss.serialize_index(index))
            scores, positions = restored.search(query, 1)
            if positions.tolist() != [[0]] or not np.isfinite(scores).all():
                raise EngineError("faiss_smoke_failed", "The FAISS round trip failed.", 503)
            result["image_query_smoke"] = True
        if candidate:
            result.update(peak_model_allocated_bytes=torch.cuda.max_memory_allocated(0),
                          peak_model_reserved_bytes=torch.cuda.max_memory_reserved(0))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-path", required=True, type=Path)
    parser.add_argument("--load-model", action="store_true")
    parser.add_argument("--image", type=Path, help="Opt in to real embedding of one permitted local page image")
    parser.add_argument("--candidate-lock", type=Path, help="Verify the isolated CUDA 13 Python 3.12 profile on an L4")
    args = parser.parse_args()
    try:
        result = check(args.model_path, load_model=args.load_model, image=args.image, candidate_lock=args.candidate_lock)
    except (SnapshotError, EngineError, ImportError, OSError, ValueError, RuntimeError) as exc:
        if isinstance(exc, SnapshotError):
            code = str(exc)
        elif isinstance(exc, EngineError):
            code = exc.code
        elif isinstance(exc, ImportError):
            code = "embedding_dependencies_missing"
        else:
            code = "gpu_readiness_failed"
        print(json.dumps({"verified": False, "code": code}))
        raise SystemExit(1) from None
    print(json.dumps(result))


if __name__ == "__main__":
    main()
