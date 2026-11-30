"""Prepare private Colab follow-ups from a verified visual retrieval baseline."""

from __future__ import annotations

import argparse
import base64
import io
import math
from pathlib import Path
import re
import runpy
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
from document_corpus import MAX_PDF_BYTES, bounded, page_map, read_json, require, sha, write_json


def restored_payloads(pdf: Path, prepared: Path, ranks: dict, rank_bytes: bytes,
                      plans: list[dict], source: bytes, source_sha: str, limit: int) -> dict[str, bytes]:
    manifest = ranks["corpus"]
    mapping = page_map(manifest)
    selected = sorted({page for plan in plans for pages in plan["selection"].values() for page in pages})
    raw_pdf = bounded(pdf, MAX_PDF_BYTES)
    require(sha(raw_pdf) == manifest["original_sha256"], "restore_original_pdf_mismatch")
    with ZipFile(io.BytesIO(source)) as original:
        source_zip = original.read("source.zip")
    require(sha(source_zip) == source_sha, "restore_source_zip_mismatch")
    payloads = {"source.zip": source_zip, "inputs/corpus.json": bounded(prepared / "corpus.json", 2_000_000),
                "inputs/questions.json": bounded(prepared / "questions.json", 2_000_000),
                "retrieval/rankings.json": rank_bytes}
    size = sum(map(len, payloads.values()))
    require(size <= limit, "expanded_restore_bundle_size_limit")
    parts = {part["id"]: part["pages"] for part in ranks["parts"]}
    with pymupdf.open(stream=raw_pdf, filetype="pdf") as doc:
        require(not doc.needs_pass and len(doc) == manifest["page_count"], "restore_original_pdf_pages_mismatch")
        for original_page in selected:
            identity, local_page = mapping[original_page]
            expected = parts[identity][local_page - 1]["image"]
            page = doc[original_page - 1]
            dimensions = tuple(math.ceil(size * 200 / 72) for size in (page.rect.width, page.rect.height))
            require(0 < dimensions[0] * dimensions[1] <= 25_000_000, "restore_page_pixel_limit")
            image = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)
            data = image.tobytes("png")
            require((image.width, image.height) == (expected["width"], expected["height"])
                    and sha(data) == expected["sha256"], "restore_original_page_image_mismatch")
            size += len(data)
            require(size <= limit, "expanded_restore_bundle_size_limit")
            payloads[f"retrieval/{identity}/pages/page-{local_page}.png"] = data
    return payloads


def prepare(bundle: Path, baseline: Path, prepared: Path, destination: Path, *,
            oracle_selection: Path | None = None, workspace: str | None = None, candidate_4b: bool = False,
            portable_pdf: Path | None = None, held_out: bool = False) -> dict:
    builder = runpy.run_path(str(ROOT / "scripts/prepare-document-colab.py"))
    verifier = runpy.run_path(str(ROOT / "scripts/verify-document-evaluation.py"))
    combined = oracle_selection is not None
    require(not held_out or (candidate_4b and not combined and portable_pdf is not None),
            "held_out_requires_portable_candidate_only")
    require(portable_pdf is None or (candidate_4b and (combined or held_out)), "restoration_requires_candidate")
    candidate_split = "held_out" if held_out else "development"
    receipt = read_json(bundle / "verification.json")
    source = bounded(bundle / "pixelrag-document-evaluation-input.zip", builder["MAX_BUNDLE"])
    require(sha(source) == receipt["bundle_sha256"], "original_retry_bundle_changed")
    retrieval, rankings, references, cases, answer_digest = verifier["followup_context"](
        baseline, prepared, receipt["bundle_sha256"],
        mode="candidate_4b" if candidate_4b and not combined else "contract_retry", candidate_split=candidate_split)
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
    restoration = restoration_zip = None
    if portable_pdf is not None:
        plans = [selection] if held_out else [oracle, selection, candidate_plan]
        payloads = restored_payloads(portable_pdf, prepared, retrieval, rankings, plans,
                                     source, receipt["members"]["source.zip"], builder["MAX_BUNDLE"])
        restoration_zip = builder["zipped_bytes"](payloads, ZIP_DEFLATED)
        require(len(restoration_zip) <= builder["MAX_BUNDLE"], "restore_bundle_size_limit")
        restoration = {"sha256": sha(restoration_zip), "members": {name: sha(data) for name, data in payloads.items()}}
    encoded = base64.b64encode(runner).decode("ascii")
    workspace_input = repr(workspace or "") if workspace or restoration else "input('Original private run workspace: ').strip()"
    cell = (f"{driver}\n\nimport base64\n"
            f"runner_source = base64.b64decode({encoded!r}, validate=True)\n"
            f"require(sha(runner_source) == {sha(runner)!r}, 'retry_runner_source_changed')\n"
            f"workspace_name = {workspace_input}\n"
            f"run_document_contract_retry(workspace_name, {selection!r}, {answer_digest!r}, runner_source, "
            f"oracle_selection={oracle!r}, candidate_manifest={candidate_manifest!r}, candidate_selection={candidate_plan!r}, "
            f"restored={restoration!r}, candidate_split={candidate_split!r})\n")
    filename = ("run-document-followups.py" if combined else
                "run-document-candidate-4b.py" if candidate_4b else "run-document-contract-retry.py")
    compile(cell, filename, "exec")
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (destination / filename).open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(cell)
    result = {"bundle_sha256": receipt["bundle_sha256"], "baseline_rankings_sha256": sha(rankings),
              "baseline_answers_sha256": answer_digest, "runner_sha256": sha(runner), "cases": list(cases),
              "held_out_cases_included": held_out, "gpu_executed": False}
    if held_out:
        result["reference_sha256"] = sha(references)
    if oracle is not None:
        result["oracle_cases"] = list(oracle["selection"])
        result["held_out_cases_included_in_retries"] = result.pop("held_out_cases_included")
    if candidate_manifest is not None:
        result["candidate_model_manifest_sha256"] = sha(candidate_manifest)
        result["candidate_split"] = candidate_split
    if candidate_plan is not None:
        result["candidate_cases"] = list(candidate_plan["selection"])
    if restoration is not None:
        bundle_filename, notebook_filename = (
            ("pixelrag-document-held-out-input.zip", "pixelrag_document_candidate_held_out.ipynb") if held_out
            else ("pixelrag-document-followups-input.zip", "pixelrag_document_followups.ipynb")
        )
        with (destination / bundle_filename).open("xb") as stream:
            stream.write(restoration_zip)
        write_json(destination / notebook_filename, {
            "nbformat": 4, "nbformat_minor": 5,
            "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4", "provenance": []},
                         "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
            "cells": [
                {"id": "instructions", "cell_type": "markdown", "metadata": {}, "source": [
                    "# PixelRAG private held-out comparison\n" if held_out else "# PixelRAG private follow-up experiments\n",
                    "Select a free T4 runtime and run the code cell below. If the saved workspace is unavailable, "
                    f"choose `{bundle_filename}` when prompted. Keep the result ZIP private.\n",
                ]},
                {"id": "followups", "cell_type": "code", "metadata": {}, "outputs": [], "execution_count": None,
                 "source": cell.splitlines(keepends=True)},
            ],
        })
        result["restoration_bundle_sha256"] = restoration["sha256"]
        result["restoration_members"] = restoration["members"]
        result["restored_source_images"] = len(payloads) - 4
        result["reference_answers_included"] = False
    write_json(destination / "verification.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("bundle", "baseline", "prepared", "destination"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--oracle-selection", type=Path, help="Include the verified reference-page run in the same cell")
    parser.add_argument("--workspace", help="Pin a known existing Colab workspace to avoid a prompt")
    parser.add_argument("--candidate-4b", action="store_true", help="Prepare a separate 4B comparison on development cases")
    parser.add_argument("--portable-pdf", type=Path, help="Verified original PDF for a one-upload fresh-runtime notebook")
    parser.add_argument("--held-out", action="store_true", help="Run only the frozen held-out 4B comparison")
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/colab").resolve()), "private_followup_destination_required")
        result = prepare(args.bundle, args.baseline, args.prepared, destination,
                         oracle_selection=args.oracle_selection, workspace=args.workspace, candidate_4b=args.candidate_4b,
                         portable_pdf=args.portable_pdf, held_out=args.held_out)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Private contract retry preparation failed.", file=sys.stderr)
        return 1
    if args.candidate_4b and args.oracle_selection:
        print(f"Prepared {len(result['oracle_cases'])} reference-page cases, {len(result['cases'])} retries, "
              f"and {len(result['candidate_cases'])} paired candidate cases.")
    elif args.candidate_4b:
        print(f"Prepared {len(result['cases'])} paired {result['candidate_split']} cases for the 4B candidate.")
    else:
        print(f"Prepared {len(result['cases'])} development retries and {len(result.get('oracle_cases', []))} reference-page cases.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
