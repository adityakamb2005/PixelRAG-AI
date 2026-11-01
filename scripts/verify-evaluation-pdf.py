"""Offline hash and bounded rendering preflight; no inference, upload or publication."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("colab_evidence", ROOT / "scripts/import-colab-results.py")
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)
from colab_retrieval import render_pages
from colab_t4 import ProbeError


def default_pdf_path(root: Path) -> Path:
    """Prefer the private sibling directory; retain the earlier ignored checkout path."""
    external = root.with_name(root.name + ".local") / "evaluation/colab/advanced-trees.pdf"
    legacy = root / ".local/evaluation/colab/advanced-trees.pdf"
    for candidate in (external, legacy):
        # An existing invalid canonical source must fail validation, not fall back.
        if candidate.exists() or candidate.is_symlink():
            return candidate
    return external


def preflight(pdf: Path, retrieval: Path, evaluation: Path, output: Path) -> dict:
    """Check exact input, then render with the existing application renderer in a subprocess."""
    private = (ROOT / ".local/evaluation").resolve()
    evidence.require(output.resolve().is_relative_to(private), "output_must_be_private_local_evaluation")
    evidence.require(not output.exists() and not output.is_symlink(), "output_already_exists")
    verified = evidence.verify_reports(evidence.read_bounded(retrieval, 5_000_000),
                                       evidence.read_bounded(evaluation, 5_000_000))
    evidence.require(pdf.is_file(), "original_pdf_missing")
    evidence.audit_artifacts(verified, pdf=pdf)  # Hash/signature/size checked BEFORE rendering.
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    pages, identity = render_pages(pdf, output, expected_pages=len(verified["retrieval"]["pages"]))
    evidence.require(identity == verified["retrieval"]["pdf"], "rendered_pdf_identity_mismatch")
    reference = verified["retrieval"]["pages"]
    # Compare all rows and full images, never just the expected LL page.
    evidence.require(pages == reference, "rendered_page_metadata_or_checksum_mismatch")
    receipt = {"source_pdf_verified": True, "rendered_pages_verified": True,
               "pages": len(pages), "dpi": identity["dpi"], "render_wall_seconds": time.perf_counter() - started,
               "retrieval_report_sha256": verified["receipt"]["retrieval_sha256"],
               "evaluation_report_sha256": verified["receipt"]["evaluation_sha256"],
               "inference_executed": False, "upload_executed": False, "application_ready": False}
    (output / "preflight.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    base = ROOT / ".local/evaluation/colab"
    parser.add_argument("--pdf", type=Path, default=default_pdf_path(ROOT))
    parser.add_argument("--retrieval", type=Path, default=base / "retrieval.json")
    parser.add_argument("--evaluation", type=Path, default=base / "evaluation.json")
    parser.add_argument("--output", type=Path, default=base / "pdf-preflight")
    args = parser.parse_args()
    try:
        receipt = preflight(args.pdf, args.retrieval, args.evaluation, args.output)
    except (evidence.EvidenceError, ProbeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        code = str(exc) if isinstance(exc, (evidence.EvidenceError, ProbeError)) else "pdf_preflight_failed"
        print(json.dumps({"verified": False, "code": code, "inference_executed": False}))
        raise SystemExit(1) from None
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
