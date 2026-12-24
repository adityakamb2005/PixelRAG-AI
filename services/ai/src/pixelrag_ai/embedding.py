import importlib.metadata
import json
from pathlib import Path
import threading
from typing import Protocol

import numpy as np
from PIL import Image

from .config import DOCUMENT_INSTRUCTION, QUERY_INSTRUCTION, UPSTREAM_REVISION, Settings
from .errors import EngineError
from . import model_snapshot


def read_embedding_image(path: Path, max_pixels: int) -> Image.Image:
    """Decode only bounded, single-frame PNG/JPEG into the model's RGB input."""
    try:
        with Image.open(path, formats=("PNG", "JPEG")) as opened:
            if (opened.format not in {"PNG", "JPEG"} or opened.width * opened.height > max_pixels
                    or getattr(opened, "n_frames", 1) != 1
                    or opened.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "CMYK"}):
                raise ValueError("unsupported raster")
            return opened.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise EngineError("invalid_embedding_image", "Embedding requires a bounded RGB-compatible PNG or JPEG.", 422) from exc


class Embedder(Protocol):
    def images(self, paths: list[Path]) -> np.ndarray: ...
    def query(self, text: str) -> np.ndarray: ...


class OfficialPixelRAGEmbedder:
    """Source-pinned official direct_gpu image backend; one shared model, batch=1.

    Query forwarding follows pinned serve/api.py's pooling, without using its global
    index state or logging query text. No CPU/mock fallback is available at runtime.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self._engine = None
        self._lock = threading.Lock()

    def _load(self):
        if self._engine is not None:
            return self._engine
        model_path = Path(self.settings.model_path)
        if self.settings.device != "cuda" or self.settings.model_revision != model_snapshot.model_pin()["revision"] or not model_path.is_dir() or model_path.resolve().name != self.settings.model_revision:
            raise EngineError("embedding_not_configured", "A pinned local model snapshot and CUDA embedding device are required.", 503)
        try:
            model_snapshot.verify_snapshot(model_path)
        except (model_snapshot.SnapshotError, OSError) as exc:
            raise EngineError("model_snapshot_invalid", "The pinned local embedding snapshot failed integrity verification.", 503) from exc
        try:
            distribution = importlib.metadata.distribution("pixelrag")
            direct = json.loads(distribution.read_text("direct_url.json") or "{}")
            if direct.get("vcs_info", {}).get("commit_id") != UPSTREAM_REVISION:
                raise EngineError("upstream_revision_mismatch", "The official PixelRAG installation must match the reviewed source revision.", 503)
            import torch
            from pixelrag_embed import embed
            if not torch.cuda.is_available():
                raise EngineError("gpu_unavailable", "The configured CUDA device is unavailable.", 503)
            # This official backend requires torchvision and trusts only the pinned local snapshot.
            self._engine = embed._init_direct_gpu(self.settings.model_path, 0)
            return self._engine
        except (ImportError, importlib.metadata.PackageNotFoundError) as exc:
            raise EngineError("embedding_dependencies_missing", "Official GPU inference dependencies are not installed.", 503) from exc

    def images(self, paths: list[Path]) -> np.ndarray:
        with self._lock:
            engine = self._load()
            from pixelrag_embed import embed
            # Keep the upstream global document instruction fixed; no request overrides.
            embed.set_instruction(DOCUMENT_INSTRUCTION)
            vectors = []
            for path in paths:
                with read_embedding_image(path, self.settings.max_page_pixels) as opened:
                    image = embed._clamp_width_pil(opened)
                    vectors.extend(embed._embed_direct_gpu(engine, "", [image]))
            return np.asarray(vectors, dtype=np.float32)

    def query(self, text: str) -> np.ndarray:
        with self._lock:
            model, processor = self._load()
            import torch
            from pixelrag_serve.api import Query, _parse_queries
            # Reuse official prompt construction, without touching upstream _state.
            messages = _parse_queries([Query(text=text)], QUERY_INSTRUCTION)[0][0]
            prompt = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            inputs = processor(text=[prompt], return_tensors="pt", padding=True)
            inputs = {key: value.to("cuda") if hasattr(value, "to") else value for key, value in inputs.items()}
            with torch.no_grad():
                hidden = model.model(**inputs).last_hidden_state
            indices = inputs["attention_mask"].sum(dim=1) - 1
            pooled = hidden[torch.arange(hidden.size(0), device=hidden.device), indices]
            return torch.nn.functional.normalize(pooled, p=2, dim=-1).cpu().float().numpy()
