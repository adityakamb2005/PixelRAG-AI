"""Package reviewed source and the authorized Advanced Trees evidence for one Colab upload."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "notebooks"), str(ROOT / "services/ai/src")]
from colab_vlm import regular, select_source

SOURCE_REVISION = "2f48baada8fa8b7b19d0d4095195b016891edcf1"
SOURCE_SHA256 = "54ccbe50402ed86cb5f7de7ce20fdc8aabafcbadc5d51e510723f256a0953ca6"
AI_SOURCES = (
    "__init__.py", "config.py", "embedding.py", "engine.py", "errors.py", "http_limits.py",
    "model-pin.json", "model_snapshot.py", "models.py", "render_worker.py", "storage.py",
    "vlm.py", "vlm_runtime.py",
)
SOURCE_FILES = (
    *(f"services/ai/src/pixelrag_ai/{name}" for name in AI_SOURCES),
    "services/ai/candidates/cu130-py313.lock", "services/ai/candidates/cu130-py313-torch.html",
    "services/ai/requirements-build.lock",
    "notebooks/colab_t4.py", "notebooks/colab_retrieval.py", "notebooks/colab_vlm.py",
    "notebooks/vlm-model-pin.json", "notebooks/deps/colab-t4-py313.lock",
    "notebooks/deps/colab-t4-py313-legacy-v1.lock",
    "scripts/import-colab-results.py", "scripts/import-colab-generation.py",
)
MAX_BUNDLE = 32 * 1024**2


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_archive() -> bytes:
    # Use the recorded source, even after production or another experiment changes.
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(SOURCE_FILES):
            data = subprocess.run(["git", "show", f"{SOURCE_REVISION}:{name}"], cwd=ROOT, check=True,
                                  capture_output=True, timeout=10).stdout
            if not 0 < len(data) <= 1_000_000:
                raise ValueError("source_blob_size_invalid")
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100600 << 16
            archive.writestr(info, data)
    content = result.getvalue()
    if sha(content) != SOURCE_SHA256:
        raise ValueError("source_archive_checksum_mismatch")
    return content


def prepare(inputs: Path, pages: Path, pdf: Path, destination: Path) -> dict:
    destination = destination.resolve()
    if not destination.is_relative_to(ROOT / ".local"):
        raise ValueError("destination_must_be_ignored")
    image, provenance = select_source(inputs, pages)
    if provenance["page_number"] != 7 or provenance["image"]["path"] != "pages/page-7.png":
        raise ValueError("unexpected_verified_ll_source")
    pdf_bytes = regular(pdf, 52_428_800)
    if not pdf_bytes.startswith(b"%PDF-") or sha(pdf_bytes) != provenance["pdf_sha256"]:
        raise ValueError("original_pdf_checksum_mismatch")
    data = {
        "source.zip": source_archive(),
        "inputs/advanced-trees.pdf": pdf_bytes,
        f"inputs/{provenance['image']['path']}": regular(image, 20_971_520),
        "inputs/retrieval.json": regular(inputs / "retrieval.json", 5_000_000),
        "inputs/evaluation.json": regular(inputs / "evaluation.json", 5_000_000),
    }
    checks = {name: sha(content) for name, content in data.items()}
    if (checks["inputs/pages/page-7.png"] != provenance["image"]["sha256"]
            or checks["inputs/retrieval.json"] != provenance["retrieval_report_sha256"]
            or checks["inputs/evaluation.json"] != provenance["evaluation_report_sha256"]):
        raise ValueError("input_changed_during_packaging")
    if sum(map(len, data.values())) > MAX_BUNDLE:
        raise ValueError("input_bundle_exceeds_size_limit")
    output = destination / str(uuid4())
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    path = output / "pixelrag-complete-gpu-input.zip"
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(data.items()):
            archive.writestr(name, content)
    return {"archive": str(path), "bundle_sha256": sha(path.read_bytes()),
            "members": checks, "bytes": path.stat().st_size, "gpu_executed": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = ROOT / ".local/evaluation/colab"
    parser.add_argument("--inputs", type=Path, default=inputs)
    parser.add_argument("--pages", type=Path, default=inputs / "pdf-preflight/pages")
    parser.add_argument("--pdf", type=Path,
                        default=ROOT.with_name(ROOT.name + ".local") / "evaluation/colab/advanced-trees.pdf")
    parser.add_argument("--destination", type=Path, default=ROOT / ".local/colab/complete-gpu")
    args = parser.parse_args()
    try:
        receipt = prepare(args.inputs, args.pages, args.pdf, args.destination)
    except Exception:
        print('{"prepared":false,"code":"complete_bundle_input_verification_failed"}')
        return 1
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
