"""Prepare one private, same-runtime retry for rejected development answers."""

from __future__ import annotations

import argparse
import base64
from pathlib import Path
import runpy
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
from document_corpus import bounded, read_json, require, sha, write_json


def prepare(bundle: Path, baseline: Path, prepared: Path, destination: Path) -> dict:
    builder = runpy.run_path(str(ROOT / "scripts/prepare-document-colab.py"))
    verifier = runpy.run_path(str(ROOT / "scripts/verify-document-evaluation.py"))
    receipt = read_json(bundle / "verification.json")
    source = bounded(bundle / "pixelrag-document-evaluation-input.zip", builder["MAX_BUNDLE"])
    require(sha(source) == receipt["bundle_sha256"], "original_retry_bundle_changed")
    retrieval, rankings, _, cases, answer_digest = verifier["followup_context"](
        baseline, prepared, receipt["bundle_sha256"], mode="contract_retry")
    parts = [part["id"] for part in retrieval["parts"]]
    driver = builder["notebook_cell"](source, receipt["members"], parts).removesuffix("run_document_baseline()\n")
    runner = subprocess.check_output(["git", "show", ":notebooks/colab_document_eval.py"], cwd=ROOT, timeout=15)
    require(0 < len(runner) <= builder["MAX_SOURCE"], "retry_runner_source_limit")
    compile(runner, "contract-retry-runner", "exec")
    selection = {"ranking_sha256": sha(rankings), "selection": cases}
    encoded = base64.b64encode(runner).decode("ascii")
    cell = (f"{driver}\n\nimport base64\n"
            f"runner_source = base64.b64decode({encoded!r}, validate=True)\n"
            f"require(sha(runner_source) == {sha(runner)!r}, 'retry_runner_source_changed')\n"
            "workspace_name = input('Original private run workspace: ').strip()\n"
            f"run_document_contract_retry(workspace_name, {selection!r}, {answer_digest!r}, runner_source)\n")
    compile(cell, "run-document-contract-retry.py", "exec")
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (destination / "run-document-contract-retry.py").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(cell)
    result = {"bundle_sha256": receipt["bundle_sha256"], "baseline_rankings_sha256": sha(rankings),
              "baseline_answers_sha256": answer_digest, "runner_sha256": sha(runner), "cases": list(cases),
              "held_out_cases_included": False, "gpu_executed": False}
    write_json(destination / "verification.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("bundle", "baseline", "prepared", "destination"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/colab").resolve()), "private_followup_destination_required")
        result = prepare(args.bundle, args.baseline, args.prepared, destination)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Private contract retry preparation failed.", file=sys.stderr)
        return 1
    print(f"Prepared one contract retry for each of {len(result['cases'])} development cases.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
