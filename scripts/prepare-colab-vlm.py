"""Build a PRIVATE, bounded experiment bundle; excludes the PDF, vectors and secrets."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "notebooks"), str(ROOT / "services/ai/src")]
from colab_vlm import digest, select_source


def prepare(inputs: Path, pdf: Path, destination: Path, pages: Path | None = None) -> dict:
    image, source = select_source(inputs, pages)
    if pdf.is_symlink() or not pdf.is_file() or digest(pdf) != source["pdf_sha256"]:
        raise ValueError("original_pdf_hash_mismatch_or_missing")
    sources = [
        *sorted((ROOT / "services/ai/src/pixelrag_ai").glob("*.py")),
        ROOT / "services/ai/src/pixelrag_ai/model-pin.json",
        ROOT / "notebooks/colab_t4.py", ROOT / "notebooks/colab_retrieval.py",
        ROOT / "notebooks/colab_vlm.py", ROOT / "notebooks/vlm-model-pin.json",
        ROOT / "notebooks/deps/colab-t4-py313.lock",
        ROOT / "notebooks/deps/colab-t4-py313-legacy-v1.lock", ROOT / "scripts/import-colab-results.py",
    ]
    # New directory per attempt preserves all previous exports, including failed attempts.
    output = destination / str(uuid4())
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    archive_path = output / "pixelrag-vlm-private.zip"
    with zipfile.ZipFile(archive_path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sources:
            if path.is_symlink() or not path.is_file():
                raise ValueError("unsafe_source")
            archive.write(path, path.relative_to(ROOT).as_posix())
        for name in ("retrieval.json", "evaluation.json"):
            archive.write(inputs / name, "inputs/" + name)
        archive.write(image, "inputs/" + source["image"]["path"])
    receipt = {"archive": str(archive_path.resolve()), "sha256": digest(archive_path),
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
