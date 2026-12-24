"""Isolated Colab FP16 experiment; never selected by the production service."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image

from pixelrag_ai.config import Settings, UPSTREAM_REVISION
from pixelrag_ai.embedding import OfficialPixelRAGEmbedder
from pixelrag_ai.model_snapshot import SnapshotError, model_pin, verify_snapshot

GIB = 1024 ** 3
MIN_FREE_GIB = 10.0  # Conservative experiment budget, not a measured minimum.
PROFILE = "colab-t4-fp16-v1"
LEGACY_DEPENDENCY_PROFILE = "colab-t4-py313-legacy-v1"
DEPENDENCY_PROFILE = "colab-t4-py313-security-v2"
CANDIDATE_DEPENDENCY_PROFILE = "colab-t4-py313-cu130-candidate"
REQUALIFIED_DEPENDENCY_PROFILE = "colab-t4-py313-cu130-requalification"
LOCKED_CUDA_PROFILES = (CANDIDATE_DEPENDENCY_PROFILE, REQUALIFIED_DEPENDENCY_PROFILE)
DEPENDENCY_LOCKS = {
    LEGACY_DEPENDENCY_PROFILE: ("notebooks/deps/colab-t4-py313-legacy-v1.lock", "126c6b8c2aa6a2188a8889d50212109ddd8167e5d61564ebde891a49cc2eb26e"),
    DEPENDENCY_PROFILE: ("notebooks/deps/colab-t4-py313.lock", "b51e1534bb0eba3c9ff48f3c0cede2f1abeb6bb156709032699d694e34a9ffd7"),
    CANDIDATE_DEPENDENCY_PROFILE: ("services/ai/candidates/cu130-py313.lock", "8892e14ebcb08d4940e60106c7003f6423c30bfb4266ba3bef6fc8fe8b2af838"),
    REQUALIFIED_DEPENDENCY_PROFILE: ("services/ai/candidates/cu130-py313-requalification.lock", "e8515a7700403fded6bcbe3a0ad3210020fd5ef0bddb01792c70e41ee43a278f"),
}


class ProbeError(RuntimeError):
    """A safe code; never include document text, paths or credentials."""


def dependency_identity(profile: str = DEPENDENCY_PROFILE) -> dict:
    if profile not in DEPENDENCY_LOCKS:
        raise ProbeError("unknown_dependency_profile")
    return {"id": profile, "lock_sha256": DEPENDENCY_LOCKS[profile][1]}


def dependency_versions(profile: str = DEPENDENCY_PROFILE) -> dict[str, str]:
    if profile not in DEPENDENCY_LOCKS:
        raise ProbeError("unknown_dependency_profile")
    filename, expected = DEPENDENCY_LOCKS[profile]
    path = Path(__file__).resolve().parents[1] / filename
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
        raise ProbeError("dependency_lock_checksum_mismatch")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ProbeError("dependency_lock_checksum_mismatch")
    return {name.lower().replace("_", "-"): version for name, version in
            re.findall(r"(?m)^([A-Za-z0-9_-]+)==([^\s]+)", data.decode("utf-8"))}


def stable_patched_pillow(version: str) -> bool:
    return (re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}", version) is not None
            and tuple(map(int, version.split("."))) >= (13, 1, 0))


def verify_dependencies(profile: str = DEPENDENCY_PROFILE) -> dict:
    versions = dependency_versions(profile)
    if profile == REQUALIFIED_DEPENDENCY_PROFILE and not stable_patched_pillow(versions.get("pillow", "")):
        raise ProbeError("stable_patched_pillow_required")
    for name, version in versions.items():
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            raise ProbeError("experiment_dependency_profile_mismatch") from None
        if installed != version:
            raise ProbeError("experiment_dependency_profile_mismatch")
    return dependency_identity(profile)


def memory(torch) -> dict:
    free, total = torch.cuda.mem_get_info(0)
    return {
        "free_gib": round(free / GIB, 4), "total_gib": round(total / GIB, 4),
        "allocated_gib": round(torch.cuda.memory_allocated(0) / GIB, 4),
        "reserved_gib": round(torch.cuda.memory_reserved(0) / GIB, 4),
        "peak_allocated_gib": round(torch.cuda.max_memory_allocated(0) / GIB, 4),
        "peak_reserved_gib": round(torch.cuda.max_memory_reserved(0) / GIB, 4),
    }


def require_memory(torch) -> None:
    free, _ = torch.cuda.mem_get_info(0)
    if free < MIN_FREE_GIB * GIB:
        raise ProbeError("insufficient_free_gpu_memory")


def preflight(torch, vision, python_version: tuple[int, int] | None = None, *,
              dependency_profile: str = DEPENDENCY_PROFILE) -> dict:
    if (python_version or sys.version_info[:2]) != (3, 13):
        raise ProbeError("expected_colab_python_313")
    if dependency_profile in LOCKED_CUDA_PROFILES:
        versions = dependency_versions(dependency_profile)
        expected_torch, expected_vision = versions["torch"], versions["torchvision"]
        actual_vision = vision.__version__
    else:
        expected_torch, expected_vision = "2.11.0+cu130", "0.26.0"
        actual_vision = vision.__version__.split("+")[0]
    if torch.__version__ != expected_torch or torch.version.cuda != "13.0":
        raise ProbeError("colab_torch_profile_changed")
    if actual_vision != expected_vision or getattr(vision.version, "cuda", None) != 13000:
        raise ProbeError("colab_torchvision_profile_mismatch")
    if not torch.cuda.is_available():
        raise ProbeError("cuda_unavailable")
    if torch.cuda.get_device_capability(0) != (7, 5) or "T4" not in torch.cuda.get_device_name(0):
        raise ProbeError("expected_t4_gpu")
    require_memory(torch)
    # Exercise the actual wheel/kernel in FP16; not a model inference result.
    sample = torch.ones((16, 16), device="cuda:0", dtype=torch.float16)
    product = sample @ sample
    if product.dtype != torch.float16 or not torch.isfinite(product).all().item():
        raise ProbeError("fp16_cuda_kernel_failed")
    torch.cuda.synchronize(0)
    del sample, product
    torch.cuda.empty_cache()
    return {
        "profile": PROFILE, "python": sys.version.split()[0],
        "torch": torch.__version__, "torchvision": vision.__version__,
        "cuda": torch.version.cuda, "cudnn": torch.backends.cudnn.version(),
        "gpu": torch.cuda.get_device_name(0), "compute_capability": [7, 5],
        "selected_dtype": "float16", "native_bf16_tensor_cores": False,
        "bf16_api_reported": bool(torch.cuda.is_bf16_supported()),
        "minimum_free_gib": MIN_FREE_GIB, "memory": memory(torch),
        "production_python_312_profile_validated": False,
    }


def verify_upstream() -> None:
    direct = json.loads(importlib.metadata.distribution("pixelrag").read_text("direct_url.json") or "{}")
    if direct.get("vcs_info", {}).get("commit_id") != UPSTREAM_REVISION:
        raise ProbeError("upstream_revision_mismatch")


def runtime_modules():
    try:
        import torch
        import torchvision
    except Exception as exc:
        raise ProbeError("torch_or_torchvision_import_failed") from exc
    return torch, torchvision


def check_model_imports() -> None:
    try:
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
        import faiss
    except Exception as exc:
        raise ProbeError("transformers_or_faiss_import_failed") from exc


def load_fp16(torch, snapshot: Path, model_class, processor_class):
    require_memory(torch)  # Immediately before any model weights are loaded.
    processor = processor_class.from_pretrained(str(snapshot), local_files_only=True, trust_remote_code=False)
    model = model_class.from_pretrained(
        str(snapshot), dtype=torch.float16, attn_implementation="sdpa",
        local_files_only=True, trust_remote_code=False,
    ).to("cuda:0").eval()
    if any(p.is_floating_point() and p.dtype != torch.float16 for p in model.parameters()):
        raise ProbeError("model_parameter_dtype_mismatch")
    return model, processor


class ColabFP16Embedder(OfficialPixelRAGEmbedder):
    """Override loading only; production image/query forwarding is inherited unchanged.

    Upstream _init_direct_gpu hard-codes BF16, including a Conv3d output cast.
    The experiment therefore loads the SAME native Qwen class explicitly in FP16.
    No upstream/global dtype monkey patch, quantization or production config change.
    """

    def _load(self):
        if self._engine is None:
            if self.settings.device != "cuda" or self.settings.model_revision != model_pin()["revision"]:
                raise ProbeError("experiment_model_profile_mismatch")
            verify_snapshot(Path(self.settings.model_path))
            verify_upstream()
            import torch
            from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
            self._engine = load_fp16(torch, Path(self.settings.model_path), Qwen3VLForConditionalGeneration, AutoProcessor)
        return self._engine


def checked(value: np.ndarray) -> np.ndarray:
    value = np.asarray(value, dtype=np.float32)
    if value.shape != (1, 2048) or not np.isfinite(value).all():
        raise ProbeError("invalid_real_embedding")
    norms = np.linalg.norm(value, axis=1)
    if not np.isfinite(norms).all() or not np.allclose(norms, 1, atol=0.02):
        raise ProbeError("invalid_real_embedding_norm")
    return np.ascontiguousarray(value)


def measured(torch, operation):
    torch.cuda.synchronize(0)
    torch.cuda.reset_peak_memory_stats(0)
    before = memory(torch)
    start = time.perf_counter()
    value = operation()
    torch.cuda.synchronize(0)
    return value, {"wall_seconds": round(time.perf_counter() - start, 6),
                   "memory_before": before, "memory_after": memory(torch)}


def page_image(source: Path, directory: Path, page: int) -> tuple[Path, dict]:
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 52_428_800:
        raise ProbeError("invalid_probe_input")
    if not 1 <= page <= 100:
        raise ProbeError("invalid_pdf_page")
    data = source.read_bytes()
    provenance = {"input_sha256": hashlib.sha256(data).hexdigest()}
    if data.startswith(b"%PDF-"):
        output = directory / "rendered"
        subprocess.run([
            sys.executable, "-m", "pixelrag_ai.render_worker", str(source), str(output),
            "100", "25000000", "200", "536870912",
        ], check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pages = json.loads((output / "render.json").read_text())
        if [item["page_number"] for item in pages] != list(range(1, len(pages) + 1)) or page > len(pages):
            raise ProbeError("invalid_rendered_page_mapping")
        path = output / f"page-{page}.png"
        provenance.update(input_kind="pdf", pdf_page_number=page, pdf_page_count=len(pages))
    else:
        path = source
        provenance.update(input_kind="image", pdf_page_number=None)
    with Image.open(path) as image:
        if image.format not in {"PNG", "JPEG"} or image.width * image.height > 25_000_000:
            raise ProbeError("invalid_probe_image")
        image.verify()
    provenance["image_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return path, provenance


def run(snapshot: Path, source: Path, page: int, question: str, output: Path, *,
        dependency_profile: str = DEPENDENCY_PROFILE) -> dict:
    dependencies = verify_dependencies(dependency_profile)
    torch, torchvision = runtime_modules()
    report = preflight(torch, torchvision, dependency_profile=dependency_profile)
    check_model_imports()
    if not question.strip() or len(question) > 8000:
        raise ProbeError("invalid_query")
    verify_snapshot(snapshot)
    verify_upstream()
    # One new private output directory per attempt; never mix old vectors/results.
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    settings = Settings(model_path=str(snapshot), model_revision=model_pin()["revision"])
    embedder = ColabFP16Embedder(settings)
    with tempfile.TemporaryDirectory(prefix="page-", dir=output) as scratch:
        image, provenance = page_image(source, Path(scratch), page)
        _, load_stats = measured(torch, embedder._load)
        images, image_stats = measured(torch, lambda: embedder.images([image]))
        query, text_stats = measured(torch, lambda: embedder.query(question))
        images, query = checked(images), checked(query)
        import faiss
        index = faiss.IndexFlatIP(2048)
        index.add(images)
        restored = faiss.deserialize_index(faiss.serialize_index(index))
        scores, positions = restored.search(query, 1)
        if positions.tolist() != [[0]] or not np.isfinite(scores).all():
            raise ProbeError("faiss_roundtrip_failed")
        np.savez_compressed(output / "embeddings.npz", image=images, text=query)
    report.update(
        completed=True, dependency_profile=dependencies,
        model_id=model_pin()["model_id"], model_revision=model_pin()["revision"],
        upstream_revision=UPSTREAM_REVISION, snapshot_checksums_verified=True,
        input=provenance, image_shape=list(images.shape), text_shape=list(query.shape),
        output_storage_dtype="float32", image_norm=float(np.linalg.norm(images)),
        text_norm=float(np.linalg.norm(query)), model_load=load_stats,
        image_embedding=image_stats, text_embedding=text_stats,
        faiss_roundtrip=True, single_image_similarity=float(scores[0, 0]),
        semantic_recall_evaluated=False, vlm_answer_evaluated=False,
        packages={name: importlib.metadata.version(name) for name in
                  ("transformers", "numpy", "Pillow", "faiss-cpu", "pixelrag")},
    )
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--dependency-profile", choices=(DEPENDENCY_PROFILE, *LOCKED_CUDA_PROFILES),
                        default=DEPENDENCY_PROFILE)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--question-file", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if args.preflight:
            dependencies = (verify_dependencies(args.dependency_profile)
                            if args.dependency_profile in LOCKED_CUDA_PROFILES else None)
            torch, torchvision = runtime_modules()
            result = preflight(torch, torchvision, dependency_profile=args.dependency_profile)
            if dependencies is not None:
                result["dependency_profile"] = dependencies
            check_model_imports()
            verify_upstream()
        else:
            if any(value is None for value in (args.model_path, args.input, args.question_file, args.output)):
                parser.error("Supply model path, input, question file and fresh output directory.")
            if args.question_file.stat().st_size > 32_000:
                raise ProbeError("invalid_query")
            result = run(args.model_path, args.input, args.page, args.question_file.read_text(), args.output,
                         dependency_profile=args.dependency_profile)
    except Exception as exc:
        code = str(exc) if isinstance(exc, (ProbeError, SnapshotError)) else (
            "gpu_out_of_memory" if type(exc).__name__ == "OutOfMemoryError" else "colab_probe_failed")
        failure = {"completed": False, "code": code}
        try:
            torch = sys.modules.get("torch")
            if torch is not None and torch.cuda.is_available():
                failure["memory"] = memory(torch)
        except Exception:
            pass
        print(json.dumps(failure))
        raise SystemExit(1) from None
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
