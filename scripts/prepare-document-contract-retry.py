"""Prepare private Colab follow-ups from a verified visual retrieval baseline."""

from __future__ import annotations

import argparse
import base64
import io
import math
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
from document_corpus import MAX_PDF_BYTES, bounded, page_map, parse_json, read_json, require, sha, write_json


def selected_sources(ranks: dict, plans: list[dict]):
    mapping = page_map(ranks["corpus"])
    selected = sorted({page for plan in plans for pages in plan["selection"].values() for page in pages})
    parts = {part["id"]: part["pages"] for part in ranks["parts"]}
    for number in selected:
        part, local = mapping[number]
        yield number, f"retrieval/{part}/pages/page-{local}.png", parts[part][local - 1]["image"]


def restored_payloads(pdf: Path, prepared: Path, ranks: dict, rank_bytes: bytes,
                      plans: list[dict], source: bytes, source_sha: str, limit: int, *,
                      execution_source: bytes | None = None) -> dict[str, bytes]:
    manifest = ranks["corpus"]
    raw_pdf = bounded(pdf, MAX_PDF_BYTES)
    require(sha(raw_pdf) == manifest["original_sha256"], "restore_original_pdf_mismatch")
    with ZipFile(io.BytesIO(source)) as original:
        source_zip = original.read("source.zip")
    require(sha(source_zip) == source_sha, "restore_source_zip_mismatch")
    payloads = {"source.zip": source_zip if execution_source is None else execution_source,
                "inputs/corpus.json": bounded(prepared / "corpus.json", 2_000_000),
                "inputs/questions.json": bounded(prepared / "questions.json", 2_000_000),
                "retrieval/rankings.json": rank_bytes}
    size = sum(map(len, payloads.values()))
    require(size <= limit, "expanded_restore_bundle_size_limit")
    with pymupdf.open(stream=raw_pdf, filetype="pdf") as doc:
        require(not doc.needs_pass and len(doc) == manifest["page_count"], "restore_original_pdf_pages_mismatch")
        for original_page, member, expected in selected_sources(ranks, plans):
            page = doc[original_page - 1]
            dimensions = tuple(math.ceil(size * 200 / 72) for size in (page.rect.width, page.rect.height))
            require(0 < dimensions[0] * dimensions[1] <= 25_000_000, "restore_page_pixel_limit")
            image = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)
            data = image.tobytes("png")
            require((image.width, image.height) == (expected["width"], expected["height"])
                    and sha(data) == expected["sha256"], "restore_original_page_image_mismatch")
            size += len(data)
            require(size <= limit, "expanded_restore_bundle_size_limit")
            payloads[member] = data
    return payloads


def frozen_restored_payloads(directory: Path, prepared: Path, ranks: dict, rank_bytes: bytes,
                             selection: dict, lineage: dict, source_sha: str, limit: int, execution_source: bytes) -> dict:
    frozen = read_json(directory / "verification.json")
    require(all(frozen.get(key) == value for key, value in lineage.items())
            and frozen["cases"] == list(selection["selection"]) and frozen["reference_answers_included"] is False,
            "frozen_held_out_lineage_mismatch")
    data = bounded(directory / "pixelrag-document-held-out-input.zip", limit)
    require(sha(data) == frozen["restoration_bundle_sha256"], "frozen_held_out_archive_changed")
    expected = {"source.zip": source_sha, "retrieval/rankings.json": sha(rank_bytes),
                **{f"inputs/{name}": sha(bounded(prepared / name, 2_000_000)) for name in ("corpus.json", "questions.json")},
                **{path: image["sha256"] for _, path, image in selected_sources(ranks, [selection])}}
    require(frozen["restoration_members"] == expected, "frozen_held_out_members_changed")
    payloads = {}
    with ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        require(len(entries) == len(expected) and sum(entry.file_size for entry in entries) <= limit,
                "frozen_held_out_archive_limits")
        for entry in entries:
            name = entry.filename
            require(name == entry.orig_filename and name in expected and name not in payloads
                    and not entry.is_dir() and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG),
                    "invalid_frozen_held_out_member")
            payloads[name] = archive.read(entry)
            require(sha(payloads[name]) == expected[name], "frozen_held_out_member_checksum_mismatch")
    payloads["source.zip"] = execution_source
    require(sum(map(len, payloads.values())) <= limit, "expanded_restore_bundle_size_limit")
    return payloads


def check_published_pillow(version: str, lock: bytes) -> None:
    from packaging.utils import parse_wheel_filename

    lines = lock.decode("utf-8").replace("\\\n", " ").splitlines()
    hashes = next((set(re.findall(r"--hash=sha256:([0-9a-f]{64})", line)) for line in lines
                   if line.startswith(f"pillow=={version} ")), set())
    with urlopen(f"https://pypi.org/pypi/Pillow/{version}/json", timeout=15) as response:
        data = response.read(1_000_001)
    require(len(data) <= 1_000_000, "published_pillow_metadata_too_large")
    metadata = parse_json(data)
    require(metadata["info"]["version"] == version, "published_pillow_version_mismatch")
    for wheel in metadata["urls"]:
        if (wheel["packagetype"] != "bdist_wheel" or wheel["yanked"] is not False
                or wheel["digests"]["sha256"] not in hashes):
            continue
        name, wheel_version, _, tags = parse_wheel_filename(wheel["filename"])
        if name == "pillow" and str(wheel_version) == version and any(
            tag.interpreter == tag.abi == "cp313" and (
                tag.platform == "manylinux2014_x86_64" or (
                    (glibc_minor := re.fullmatch(r"manylinux_2_([0-9]+)_x86_64", tag.platform)) is not None
                    and int(glibc_minor[1]) <= 28)) for tag in tags
        ):
            return
    raise ValueError("official_colab_pillow_wheel_not_locked")


def qualified_colab_source(builder: dict) -> tuple[tuple[str, ...], tuple[str, str, str], bytes]:
    from colab_t4 import DEPENDENCY_LOCKS, REQUALIFIED_DEPENDENCY_PROFILE, dependency_versions, stable_patched_pillow

    profile = REQUALIFIED_DEPENDENCY_PROFILE
    filename, digest = DEPENDENCY_LOCKS[profile]
    pillow = dependency_versions(profile).get("pillow", "")
    require(stable_patched_pillow(pillow), "stable_patched_pillow_required")
    source_files = tuple(filename if name == "services/ai/candidates/cu130-py313.lock" else name
                         for name in builder["SOURCE_FILES"])
    source = builder["source_bundle"](source_files)
    with ZipFile(io.BytesIO(source)) as archive:
        lock = archive.read(filename)
    require(sha(lock) == digest, "staged_requalified_lock_mismatch")
    check_published_pillow(pillow, lock)

    # Audit the exact shippable lock, including the public version of CUDA wheels.
    audit = runpy.run_path(str(ROOT / "scripts/audit-python-locks.py"))
    exact = set(audit["locked_packages"](ROOT / filename))
    packages = sorted(exact | {(name, version.split("+", 1)[0]) for name, version in exact if "+" in version})
    require(sha(bounded(ROOT / filename, 1_000_000)) == digest, "requalified_lock_changed_during_preparation")
    require(not audit["summarize"](packages, audit["request_batch"](packages)), "requalified_lock_has_advisories")
    return source_files, (profile, filename, digest), source


def prepare(bundle: Path, baseline: Path, prepared: Path, destination: Path, *,
            oracle_selection: Path | None = None, workspace: str | None = None, candidate_4b: bool = False,
            portable_pdf: Path | None = None, held_out: bool = False, requalified_pair: bool = False,
            frozen_held_out: Path | None = None) -> dict:
    builder = runpy.run_path(str(ROOT / "scripts/prepare-document-colab.py"))
    verifier = runpy.run_path(str(ROOT / "scripts/verify-document-evaluation.py"))
    combined = oracle_selection is not None
    require(not held_out or (candidate_4b and not combined and (portable_pdf is not None or frozen_held_out is not None)),
            "held_out_requires_portable_candidate_only")
    require(portable_pdf is None or (candidate_4b and (combined or held_out)), "restoration_requires_candidate")
    require(not requalified_pair or (held_out and workspace is None), "requalified_pair_requires_portable_held_out")
    require(frozen_held_out is None or (requalified_pair and portable_pdf is None), "frozen_input_requires_requalified_pair")
    source_files, generation_profile, execution_source = (qualified_colab_source(builder) if requalified_pair
                                                           else (builder["SOURCE_FILES"], None, None))
    candidate_split = "held_out" if held_out else "development"
    receipt = read_json(bundle / "verification.json")
    source = bounded(bundle / "pixelrag-document-evaluation-input.zip", builder["MAX_BUNDLE"])
    require(sha(source) == receipt["bundle_sha256"], "original_retry_bundle_changed")
    retrieval, rankings, references, cases, answer_digest = verifier["followup_context"](
        baseline, prepared, receipt["bundle_sha256"],
        mode="candidate_4b" if candidate_4b and not combined else "contract_retry", candidate_split=candidate_split)
    parts = [part["id"] for part in retrieval["parts"]]
    driver = builder["notebook_cell"](source, receipt["members"], parts, source_files=source_files,
                                     generation_profile=generation_profile).removesuffix("run_document_baseline()\n")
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
    if frozen_held_out is not None:
        lineage = {"bundle_sha256": receipt["bundle_sha256"], "baseline_rankings_sha256": sha(rankings),
                   "baseline_answers_sha256": answer_digest, "reference_sha256": sha(references),
                   "candidate_model_manifest_sha256": sha(candidate_manifest), "candidate_split": candidate_split}
        payloads = frozen_restored_payloads(frozen_held_out, prepared, retrieval, rankings, selection, lineage,
                                            receipt["members"]["source.zip"], builder["MAX_BUNDLE"], execution_source)
    elif portable_pdf is not None:
        plans = [selection] if held_out else [oracle, selection, candidate_plan]
        payloads = restored_payloads(portable_pdf, prepared, retrieval, rankings, plans,
                                     source, receipt["members"]["source.zip"], builder["MAX_BUNDLE"],
                                     execution_source=execution_source)
    if portable_pdf is not None or frozen_held_out is not None:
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
            f"restored={restoration!r}, candidate_split={candidate_split!r}, requalified_pair={requalified_pair!r})\n")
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
    if generation_profile is not None:
        result["generation_dependencies"] = {"id": generation_profile[0], "lock_sha256": generation_profile[2]}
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
    evidence = parser.add_mutually_exclusive_group()
    evidence.add_argument("--portable-pdf", type=Path, help="Verified original PDF for a one-upload fresh-runtime notebook")
    evidence.add_argument("--frozen-held-out", type=Path, help="Previously verified private held-out ZIP and receipt")
    parser.add_argument("--held-out", action="store_true", help="Run only the frozen held-out 4B comparison")
    parser.add_argument("--requalified-pair", action="store_true", help="Run 2B and 4B on the same audited stable runtime")
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/colab").resolve()), "private_followup_destination_required")
        result = prepare(args.bundle, args.baseline, args.prepared, destination,
                         oracle_selection=args.oracle_selection, workspace=args.workspace, candidate_4b=args.candidate_4b,
                         portable_pdf=args.portable_pdf, held_out=args.held_out, requalified_pair=args.requalified_pair,
                         frozen_held_out=args.frozen_held_out)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        qualification_codes = {"stable_patched_pillow_required", "staged_requalified_lock_mismatch",
                               "requalified_lock_changed_during_preparation", "requalified_lock_has_advisories",
                               "published_pillow_version_mismatch", "official_colab_pillow_wheel_not_locked"}
        code = str(error) if isinstance(error, ValueError) and str(error) in qualification_codes else type(error).__name__
        print(f"Private follow-up preparation stopped ({code}).", file=sys.stderr)
        return 1
    if args.candidate_4b and args.oracle_selection:
        print(f"Prepared {len(result['oracle_cases'])} reference-page cases, {len(result['cases'])} retries, "
              f"and {len(result['candidate_cases'])} paired candidate cases.")
    elif args.requalified_pair:
        print(f"Prepared {len(result['cases'])} held-out cases for paired 2B and 4B generation.")
    elif args.candidate_4b:
        print(f"Prepared {len(result['cases'])} paired {result['candidate_split']} cases for the 4B candidate.")
    else:
        print(f"Prepared {len(result['cases'])} development retries and {len(result.get('oracle_cases', []))} reference-page cases.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
