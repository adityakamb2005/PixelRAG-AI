"""Offline deployment checks; optional real model load and local image/query inference."""

import argparse
import importlib.metadata
import json
from pathlib import Path

import numpy as np

from .config import Settings, UPSTREAM_REVISION
from .embedding import OfficialPixelRAGEmbedder
from .errors import EngineError
from .model_snapshot import SnapshotError, model_pin, verify_snapshot


def _vectors(value: np.ndarray, count: int) -> None:
    if (
        value.shape != (count, 2048)
        or not np.isfinite(value).all()
        or not np.allclose(np.linalg.norm(value, axis=1), 1, atol=0.01)
    ):
        raise EngineError("invalid_embedding_output", "Embedding smoke validation failed.", 503)


def check(model_path: Path, *, load_model: bool = False, image: Path | None = None) -> dict:
    result = verify_snapshot(model_path)
    expected = {
        "torch": "2.9.1+cu129", "torchvision": "0.24.1+cu129",
        "transformers": "4.57.1", "faiss-cpu": "1.11.0",
    }
    for package, version in expected.items():
        if importlib.metadata.version(package) != version:
            raise EngineError("embedding_dependency_mismatch", "Install the reviewed GPU dependency lock.", 503)
    direct = json.loads(importlib.metadata.distribution("pixelrag").read_text("direct_url.json") or "{}")
    if direct.get("vcs_info", {}).get("commit_id") != UPSTREAM_REVISION:
        raise EngineError("upstream_revision_mismatch", "Install the reviewed PixelRAG source revision.", 503)
    import torch
    if torch.version.cuda != "12.9" or not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise EngineError("gpu_unavailable", "A CUDA device with BF16 support is required.", 503)
    result.update(cuda=True, bf16=True, model_loaded=False, image_query_smoke=False)
    if load_model or image is not None:
        settings = Settings(model_path=str(model_path.resolve()), model_revision=model_pin()["revision"])
        embedder = OfficialPixelRAGEmbedder(settings)
        embedder._load()
        result["model_loaded"] = True
        if image is not None:
            if image.is_symlink() or not image.is_file() or image.stat().st_size > 52_428_800:
                raise EngineError("invalid_smoke_image", "Use a bounded local page image.", 503)
            from PIL import Image
            with Image.open(image) as opened:
                if opened.width * opened.height > 25_000_000:
                    raise EngineError("invalid_smoke_image", "Use a bounded local page image.", 503)
            images = embedder.images([image.resolve()])
            query = embedder.query("Retrieve images relevant to the diagram on this page.")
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
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-path", required=True, type=Path)
    parser.add_argument("--load-model", action="store_true")
    parser.add_argument("--image", type=Path, help="Opt in to real embedding of one permitted local page image")
    args = parser.parse_args()
    try:
        result = check(args.model_path, load_model=args.load_model, image=args.image)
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
