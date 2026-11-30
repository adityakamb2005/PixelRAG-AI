"""Prepare one private, same-runtime retry for rejected development answers."""

from __future__ import annotations

import argparse
import base64
from pathlib import Path
import re
import runpy
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
from document_corpus import bounded, read_json, require, sha, write_json


def prepare(bundle: Path, baseline: Path, prepared: Path, destination: Path, *,
            oracle_selection: Path | None = None, workspace: str | None = None, candidate_4b: bool = False) -> dict:
    builder = runpy.run_path(str(ROOT / "scripts/prepare-document-colab.py"))
    verifier = runpy.run_path(str(ROOT / "scripts/verify-document-evaluation.py"))
    combined = oracle_selection is not None
    receipt = read_json(bundle / "verification.json")
    source = bounded(bundle / "pixelrag-document-evaluation-input.zip", builder["MAX_BUNDLE"])
    require(sha(source) == receipt["bundle_sha256"], "original_retry_bundle_changed")
    retrieval, rankings, _, cases, answer_digest = verifier["followup_context"](
        baseline, prepared, receipt["bundle_sha256"], mode="candidate_4b" if candidate_4b and not combined else "contract_retry")
    parts = [part["id"] for part in retrieval["parts"]]
    driver = builder["notebook_cell"](source, receipt["members"], parts).removesuffix("run_document_baseline()\n")
    runner = subprocess.check_output(["git", "show", ":notebooks/colab_document_eval.py"], cwd=ROOT, timeout=15)
    require(0 < len(runner) <= builder["MAX_SOURCE"], "retry_runner_source_limit")
    compile(runner, "contract-retry-runner", "exec")
    candidate_manifest = None
    candidate_plan = None
    if candidate_4b:
        candidate_manifest = subprocess.check_output(["git", "show", ":notebooks/vlm-candidate-qwen3-vl-4b.json"],
                                                     cwd=ROOT, timeout=15)
        _, expected_sha = verifier["candidate_pin"]()
        require(sha(candidate_manifest) == expected_sha, "candidate_pin_mismatch")
        if combined:
            _, candidate_rankings, _, candidate_cases, candidate_answers_sha = verifier["followup_context"](
                baseline, prepared, receipt["bundle_sha256"], mode="candidate_4b")
            require(candidate_rankings == rankings and candidate_answers_sha == answer_digest, "followup_baseline_changed")
            candidate_plan = {"ranking_sha256": sha(rankings), "selection": candidate_cases}
    selection = {"ranking_sha256": sha(rankings), "selection": cases}
    oracle = None
    if oracle_selection is not None:
        _, _, _, oracle_cases, _ = verifier["followup_context"](
            baseline, prepared, receipt["bundle_sha256"], mode="oracle")
        oracle = read_json(oracle_selection)
        require(bool(oracle_cases) and oracle == {"ranking_sha256": sha(rankings), "selection": oracle_cases},
                "original_oracle_selection_changed")
    if workspace is not None:
        require(re.fullmatch(r"pixelrag-document-[a-z0-9_]{8}", workspace) is not None,
                "invalid_followup_workspace")
    encoded = base64.b64encode(runner).decode("ascii")
    workspace_input = repr(workspace) if workspace else "input('Original private run workspace: ').strip()"
    cell = (f"{driver}\n\nimport base64\n"
            f"runner_source = base64.b64decode({encoded!r}, validate=True)\n"
            f"require(sha(runner_source) == {sha(runner)!r}, 'retry_runner_source_changed')\n"
            f"workspace_name = {workspace_input}\n"
            f"run_document_contract_retry(workspace_name, {selection!r}, {answer_digest!r}, runner_source, "
            f"oracle_selection={oracle!r}, candidate_manifest={candidate_manifest!r}, candidate_selection={candidate_plan!r})\n")
    filename = ("run-document-followups.py" if combined else
                "run-document-candidate-4b.py" if candidate_4b else "run-document-contract-retry.py")
    compile(cell, filename, "exec")
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (destination / filename).open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(cell)
    result = {"bundle_sha256": receipt["bundle_sha256"], "baseline_rankings_sha256": sha(rankings),
              "baseline_answers_sha256": answer_digest, "runner_sha256": sha(runner), "cases": list(cases),
              "held_out_cases_included": False, "gpu_executed": False}
    if oracle is not None:
        result["oracle_cases"] = list(oracle["selection"])
        result["held_out_cases_included_in_retries"] = result.pop("held_out_cases_included")
    if candidate_manifest is not None:
        result["candidate_model_manifest_sha256"] = sha(candidate_manifest)
    if candidate_plan is not None:
        result["candidate_cases"] = list(candidate_plan["selection"])
    write_json(destination / "verification.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("bundle", "baseline", "prepared", "destination"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--oracle-selection", type=Path, help="Include the verified reference-page run in the same cell")
    parser.add_argument("--workspace", help="Pin a known existing Colab workspace to avoid a prompt")
    parser.add_argument("--candidate-4b", action="store_true", help="Prepare a separate 4B comparison on development cases")
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/colab").resolve()), "private_followup_destination_required")
        result = prepare(args.bundle, args.baseline, args.prepared, destination,
                         oracle_selection=args.oracle_selection, workspace=args.workspace, candidate_4b=args.candidate_4b)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Private contract retry preparation failed.", file=sys.stderr)
        return 1
    if args.candidate_4b and args.oracle_selection:
        print(f"Prepared {len(result['oracle_cases'])} reference-page cases, {len(result['cases'])} retries, "
              f"and {len(result['candidate_cases'])} paired candidate cases.")
    elif args.candidate_4b:
        print(f"Prepared {len(result['cases'])} paired development cases for the 4B candidate.")
    else:
        print(f"Prepared {len(result['cases'])} development retries and {len(result.get('oracle_cases', []))} reference-page cases.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
