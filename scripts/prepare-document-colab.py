"""Build a private one-upload visual document notebook with exact source hashes."""

from __future__ import annotations

import argparse
import ast
import io
from pathlib import Path
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
from document_corpus import MAX_PDF_BYTES, bounded, page_map, parse_json, require, sha, validate_questions, write_json

MAX_BUNDLE = 32 * 1024**2
MAX_SOURCE = 1024**2
AI_SOURCES = (
    "__init__.py", "config.py", "embedding.py", "engine.py", "errors.py", "http_limits.py",
    "model-pin.json", "model_snapshot.py", "models.py", "render_worker.py", "storage.py", "vlm.py", "vlm_runtime.py",
)
SOURCE_FILES = (
    *(f"services/ai/src/pixelrag_ai/{name}" for name in AI_SOURCES),
    "services/ai/candidates/cu130-py313.lock", "services/ai/candidates/cu130-py313-torch.html",
    "services/ai/requirements-build.lock", "notebooks/colab_t4.py", "notebooks/colab_retrieval.py",
    "notebooks/colab_vlm.py", "notebooks/colab_document_eval.py", "notebooks/vlm-model-pin.json",
    "evaluation/document_corpus.py",
)


def zipped_bytes(payloads: dict[str, bytes], compression: int) -> bytes:
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=compression) as archive:
        for name, data in sorted(payloads.items()):
            member = ZipInfo(name)
            member.create_system = 3
            member.external_attr = 0o100600 << 16
            archive.writestr(member, data, compress_type=compression)
    return stream.getvalue()


def source_bundle(files: tuple[str, ...] = SOURCE_FILES) -> bytes:
    payloads = {}
    for name in files:
        data = subprocess.check_output(["git", "show", f":{name}"], cwd=ROOT, timeout=15)
        require(0 < len(data) <= MAX_SOURCE, "source_byte_limit")
        payloads[name] = data
    result = zipped_bytes(payloads, ZIP_STORED)
    require(len(result) <= MAX_SOURCE, "source_archive_limit")
    return result


def shared_bootstrap(source: str) -> str:
    """Use the already-reviewed Colab helpers without running the original experiment."""
    constants = {"GIB", "MAX_BUNDLE", "MAX_SOURCE", "CONTENT", "PROFILE", "LOCK", "LOCK_SHA", "UPSTREAM",
                 "UV_WHEEL_SHA", "EMBED_REVISION", "VLM_REVISION"}
    helpers = {"ValidationStopped", "require", "sha", "archive_members", "colab_workspace", "colab_files",
               "download_results", "runtime_host", "torch_hardware", "nvidia_hardware", "hardware", "environment", "run",
               "read_receipt", "stdout_receipt", "previous_workspace", "candidate_environment", "install", "model_snapshot"}
    code = []
    found = set()
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            code.append(ast.get_source_segment(source, node))
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in constants:
                code.append(ast.get_source_segment(source, node))
                found.add(node.targets[0].id)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in helpers:
            code.append(ast.get_source_segment(source, node))
            found.add(node.name)
    require(found == constants | helpers, "reviewed_runtime_helper_missing")
    return "\n\n".join(code)


def notebook_cell(bundle: bytes, members: dict[str, str], parts: list[str], *,
                  source_files: tuple[str, ...] = SOURCE_FILES,
                  generation_profile: tuple[str, str, str] | None = None) -> str:
    notebook = parse_json((ROOT / "notebooks/pixelrag_complete_gpu_validation.ipynb").read_bytes())
    original = next(cell for cell in notebook["cells"] if cell["cell_type"] == "code")
    bootstrap = shared_bootstrap("".join(original["source"]))
    driver = (ROOT / "notebooks/colab_document_driver.py").read_text(encoding="utf-8")
    configuration = (f"DOCUMENT_BUNDLE_SHA = {sha(bundle)!r}\nDOCUMENT_MEMBER_SHAS = {members!r}\n"
                     f"DOCUMENT_SOURCE_FILES = {source_files!r}\nDOCUMENT_PARTS = {parts!r}")
    if generation_profile is not None:
        configuration += f"\nPROFILE, LOCK, LOCK_SHA = {generation_profile!r}"
    cell = f"{bootstrap}\n\n{configuration}\n\n{driver}\n\nrun_document_baseline()\n"
    compile(cell, "pixelrag_document_evaluation.ipynb", "exec")
    return cell


def prepare(inputs: Path, destination: Path) -> dict:
    require(inputs.is_dir() and not inputs.is_symlink(), "unsafe_input_directory")
    corpus = bounded(inputs / "corpus.json", 2_000_000)
    questions_data = bounded(inputs / "questions.json", 2_000_000)
    manifest = parse_json(corpus)
    page_map(manifest)
    questions = parse_json(questions_data)
    validate_questions(questions)
    payloads = {"source.zip": source_bundle(), "inputs/corpus.json": corpus, "inputs/questions.json": questions_data}
    for part in manifest["parts"]:
        data = bounded(inputs / part["filename"], MAX_PDF_BYTES)
        require(data.startswith(b"%PDF-") and sha(data) == part["sha256"], "subset_checksum_mismatch")
        payloads[f"inputs/{part['filename']}"] = data
    require(sum(map(len, payloads.values())) <= MAX_BUNDLE, "expanded_bundle_size_limit")
    bundle = zipped_bytes(payloads, ZIP_DEFLATED)
    require(len(bundle) <= MAX_BUNDLE, "bundle_size_limit")
    members = {name: sha(data) for name, data in payloads.items()}
    cell = notebook_cell(bundle, members, [part["id"] for part in manifest["parts"]])
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (destination / "pixelrag-document-evaluation-input.zip").open("xb") as stream:
        stream.write(bundle)
    write_json(destination / "pixelrag_document_evaluation.ipynb", {
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4", "provenance": []},
                     "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
        "cells": [
            {"id": "instructions", "cell_type": "markdown", "metadata": {}, "source": [
                "# PixelRAG visual document evaluation\n",
                "Select a free T4 runtime. Run the next cell and upload the matching private input ZIP. ",
                "Keep the result ZIP private. The notebook never reads reference answers. ",
                "After offline scoring, an optional new cell calling `run_document_oracle()` ",
                "can reuse this connected runtime with the selection-only JSON.\n",
            ]},
            {"id": "baseline", "cell_type": "code", "metadata": {}, "outputs": [], "execution_count": None,
             "source": cell.splitlines(keepends=True)},
        ],
    })
    with (destination / "run-document-evaluation.py").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(cell)
    for name, entry_point in (("recover-document-generation.py", "run_document_baseline"),
                              ("recover-document-oracle.py", "run_document_oracle")):
        recovery = cell.removesuffix("run_document_baseline()\n")
        recovery += ('workspace_name = input("Original private run workspace: ").strip()\n'
                     'require(bool(workspace_name), "document_resume_workspace_missing_or_invalid")\n'
                     f'{entry_point}(resume=workspace_name)\n')
        compile(recovery, name, "exec")
        with (destination / name).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(recovery)
    receipt = {"bundle_sha256": sha(bundle), "members": members, "pages": manifest["page_count"],
               "questions": len(questions), "reference_answers_included": False, "gpu_executed": False}
    write_json(destination / "verification.json", receipt)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local").resolve()), "private_bundle_destination_required")
        receipt = prepare(args.inputs, destination)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Private document bundle preparation failed.", file=sys.stderr)
        return 1
    print(f"Prepared {receipt['pages']} pages and {receipt['questions']} questions under {destination}.")
    print(f"Bundle SHA-256 {receipt['bundle_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
