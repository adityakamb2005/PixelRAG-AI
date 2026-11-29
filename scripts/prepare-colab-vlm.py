"""Build a PRIVATE, bounded experiment bundle; excludes the PDF, vectors and secrets."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
from uuid import uuid4
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "notebooks"), str(ROOT / "services/ai/src")]
from colab_vlm import regular, select_source

# Keep these bounds in sync with the Colab upload cell. Only the modules needed
# by the generation experiment and its retrieval evidence verifier travel with it.
MAX_EXPANDED = 16 * 1024**2
MAX_ARCHIVE = 12 * 1024**2
AI_SOURCES = (
    "__init__.py", "config.py", "embedding.py", "engine.py", "errors.py", "http_limits.py",
    "model-pin.json", "model_snapshot.py", "models.py", "storage.py", "vlm.py", "vlm_runtime.py",
)


def prepare(inputs: Path, pdf: Path, destination: Path, pages: Path | None = None) -> dict:
    destination = destination.resolve()
    if destination.is_relative_to(ROOT) and not destination.is_relative_to(ROOT / ".local"):
        raise ValueError("in_checkout_destination_must_be_private")
    image, source = select_source(inputs, pages)
    if hashlib.sha256(regular(pdf, 52_428_800)).hexdigest() != source["pdf_sha256"]:
        raise ValueError("original_pdf_hash_mismatch_or_missing")
    sources = [
        *(ROOT / "services/ai/src/pixelrag_ai" / name for name in AI_SOURCES),
        ROOT / "notebooks/colab_t4.py", ROOT / "notebooks/colab_retrieval.py",
        ROOT / "notebooks/colab_vlm.py", ROOT / "notebooks/vlm-model-pin.json",
        ROOT / "notebooks/deps/colab-t4-py313.lock",
        ROOT / "notebooks/deps/colab-t4-py313-legacy-v1.lock", ROOT / "scripts/import-colab-results.py",
    ]
    inputs_to_pack = [
        (inputs / "retrieval.json", "inputs/retrieval.json", source["retrieval_report_sha256"]),
        (inputs / "evaluation.json", "inputs/evaluation.json", source["evaluation_report_sha256"]),
        (image, "inputs/" + source["image"]["path"], source["image"]["sha256"]),
    ]
    buffer = io.BytesIO()
    remaining = MAX_EXPANDED
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sources:
            if path.resolve() != path:
                raise ValueError("unsafe_source")
            data = regular(path, remaining)
            remaining -= len(data)
            archive.writestr(path.relative_to(ROOT).as_posix(), data)
        for path, name, expected_hash in inputs_to_pack:
            data = regular(path, remaining)
            if hashlib.sha256(data).hexdigest() != expected_hash:
                raise ValueError("bundle_input_changed")
            remaining -= len(data)
            archive.writestr(name, data)
    archive_bytes = buffer.getvalue()
    if len(archive_bytes) > MAX_ARCHIVE:
        raise ValueError("bundle_exceeds_upload_limit")
    # No private output is created until the notebook's size and provenance checks pass.
    output = destination / str(uuid4())
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    archive_path = output / "pixelrag-vlm-private.zip"
    with archive_path.open("xb") as stream:
        stream.write(archive_bytes)
    receipt = {"archive": str(archive_path.resolve()), "sha256": hashlib.sha256(archive_bytes).hexdigest(),
               "private_document_image_included": True, "pdf_included": False,
               "source": source, "inference_executed": False}
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True, help="Verified reports plus pages/page-N.png")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--pages", type=Path, help="Optional verified page PNG directory outside the report directory")
    parser.add_argument("--destination", type=Path, default=ROOT / ".local/colab/vlm")
    args = parser.parse_args()
    try:
        receipt = prepare(args.inputs, args.pdf, args.destination, args.pages)
    except Exception:
        print(json.dumps({"prepared": False, "code": "private_input_verification_failed"}))
        raise SystemExit(1) from None
    print(json.dumps({"prepared": True, "archive": receipt["archive"], "sha256": receipt["sha256"],
                      "page_number": receipt["source"]["page_number"], "inference_executed": False}, indent=2))


if __name__ == "__main__":
    main()
