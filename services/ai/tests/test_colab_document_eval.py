"""CPU checks for the one-upload corpus path and private result verifier."""

import importlib.util
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZipFile

import faiss
import numpy as np
import pymupdf
import pytest

from test_document_corpus import corpus, source

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / path) for path in ("notebooks", "evaluation")]
import colab_document_eval as runner
from colab_t4 import dependency_versions


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load_tool("prepare-document-colab")
followups = load_tool("prepare-document-contract-retry")
verifier = load_tool("verify-document-evaluation")


def array_bytes(matrix):
    stream = io.BytesIO()
    np.save(stream, matrix, allow_pickle=False)
    return stream.getvalue()


def fixture_measurement(wall=0.5):
    memory = {"total_gib": 14.5, "free_gib": 9.0, "allocated_gib": 3.0, "reserved_gib": 4.0,
              "peak_allocated_gib": 3.5, "peak_reserved_gib": 4.2}
    return {"wall_seconds": wall, "memory_before": memory.copy(), "memory_after": memory.copy()}


@pytest.fixture
def visual_source(source, tmp_path):
    directory = tmp_path / "inputs"
    manifest = corpus.split_pdf(source, directory, [4, 2])
    questions = [{"id": "q001", "query": "Use both fixture pages."}]
    corpus.write_json(directory / "questions.json", questions)
    return directory, manifest, questions


def test_bundle_excludes_references_and_notebook_verifies_upload(visual_source, tmp_path, monkeypatch):
    directory, manifest, _ = visual_source
    corpus.write_json(directory / "references.private.json", {"private_answer": True})
    fake_source = {name: name.encode() for name in builder.SOURCE_FILES}
    fake_source["services/ai/candidates/cu130-py313.lock"] = (ROOT / "services/ai/candidates/cu130-py313.lock").read_bytes()
    monkeypatch.setattr(builder, "source_bundle", lambda: builder.zipped_bytes(fake_source, 0))
    output = tmp_path / "out"
    receipt = builder.prepare(directory, output)
    assert receipt["pages"] == 6 and receipt["questions"] == 1 and not receipt["gpu_executed"]
    oracle = (output / "recover-document-oracle.py").read_text(encoding="utf-8")
    assert oracle.endswith("run_document_oracle(resume=workspace_name)\n")
    compile(oracle, "fixture-oracle-recovery", "exec")
    notebook = corpus.read_json(output / "pixelrag_document_evaluation.ipynb")
    assert notebook["nbformat"] == 4 and len(notebook["cells"]) == 2
    baseline = notebook["cells"][1]
    assert baseline["cell_type"] == "code" and baseline["outputs"] == [] and baseline["execution_count"] is None
    cell = "".join(baseline["source"]).strip().removesuffix("run_document_baseline()")
    scope = {}
    exec(compile(cell, "test-corpus-notebook", "exec"), scope)
    double = tmp_path / "model-runtime"
    double.mkdir()
    archive = output / "pixelrag-document-evaluation-input.zip"
    with ZipFile(archive) as zipped:
        assert set(zipped.namelist()) == {"source.zip", "inputs/corpus.json", "inputs/questions.json",
                                         *(f"inputs/{part['filename']}" for part in manifest["parts"])}
    root = scope["unpack_document_bundle"](archive, double)
    assert runner.read_inputs(root / "inputs")[0] == manifest
    invalid = output / "tampered.zip"
    invalid.write_bytes(archive.read_bytes() + b"bad")
    with pytest.raises(scope["ValidationStopped"], match="private_bundle_sha_mismatch"):
        scope["unpack_document_bundle"](invalid, double)
    missing = double / "partial" / "uncreated"
    with ZipFile(scope["document_package"](double, {"status": "stopped"}, missing, missing)) as stopped:
        assert stopped.namelist() == ["run.json"]


def test_model_inputs_reject_reference_files_and_pdf_mutation(visual_source):
    directory, manifest, _ = visual_source
    path = directory / "references.private.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="unexpected_corpus_input_members"):
        runner.read_inputs(directory)
    path.unlink()
    pdf = directory / manifest["parts"][1]["filename"]
    pdf.write_bytes(pdf.read_bytes() + b"%changed")
    with pytest.raises(ValueError, match="subset_checksum_mismatch"):
        runner.read_inputs(directory)


@pytest.fixture
def restored_upload(source, visual_source):
    prepared, manifest, _ = visual_source
    with pymupdf.open(source) as pdf:
        image = pdf[4].get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)
        pixels = image.tobytes("png")
    entry = {"width": image.width, "height": image.height, "path": "pages/page-1.png", "sha256": corpus.sha(pixels)}
    ranks = {"corpus": manifest, "parts": [{"id": "part-02", "pages": [{"image": entry}]}]}
    rankings = json.dumps(ranks).encode()
    selection = {"ranking_sha256": corpus.sha(rankings), "selection": {"q001": [5]}}
    files = {name: name.encode() for name in builder.SOURCE_FILES}
    lock = "services/ai/candidates/cu130-py313.lock"
    files[lock] = (ROOT / lock).read_bytes()
    source_zip = builder.zipped_bytes(files, 0)
    original = builder.zipped_bytes({"source.zip": source_zip}, 0)
    args = (source, prepared, ranks, rankings, [selection], original, corpus.sha(source_zip), builder.MAX_BUNDLE)
    payloads = followups.restored_payloads(*args)
    assert set(payloads) == {"source.zip", "inputs/corpus.json", "inputs/questions.json", "retrieval/rankings.json",
                             "retrieval/part-02/pages/page-1.png"}
    assert payloads["retrieval/part-02/pages/page-1.png"] == pixels
    upload = builder.zipped_bytes(payloads, 0)
    specification = {"sha256": corpus.sha(upload), "members": {name: corpus.sha(data) for name, data in payloads.items()}}
    return upload, specification, selection, args, entry


def test_restore_rejects_changed_source_evidence(restored_upload):
    _, _, _, args, entry = restored_upload
    with pytest.raises(ValueError, match="expanded_restore_bundle_size_limit"):
        followups.restored_payloads(*args[:-1], 1)
    entry["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="restore_original_page_image_mismatch"):
        followups.restored_payloads(*args)


@pytest.mark.parametrize("modified", [False, True])
def test_requalified_bundle_reuses_only_verified_frozen_images(restored_upload, tmp_path, modified):
    upload, specification, selection, args, _ = restored_upload
    _, prepared, ranks, rank_bytes, _, _, source_sha, limit = args
    if modified:
        with ZipFile(io.BytesIO(upload)) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        entries["retrieval/part-02/pages/page-1.png"] = b"replaced bytes"
        upload = builder.zipped_bytes(entries, 0)
    lineage = {"reference_sha256": "a" * 64, "candidate_split": "held_out"}
    corpus.write_json(tmp_path / "verification.json", {
        **lineage, "cases": list(selection["selection"]), "reference_answers_included": False,
        "restoration_bundle_sha256": corpus.sha(upload), "restoration_members": specification["members"],
    })
    (tmp_path / "pixelrag-document-held-out-input.zip").write_bytes(upload)
    inputs = (tmp_path, prepared, ranks, rank_bytes, selection, lineage, source_sha, limit, b"qualified source")
    if modified:
        with pytest.raises(ValueError, match="frozen_held_out_member_checksum_mismatch"):
            followups.frozen_restored_payloads(*inputs)
    else:
        restored = followups.frozen_restored_payloads(*inputs)
        assert restored.pop("source.zip") == b"qualified source"
        assert {name: corpus.sha(payload) for name, payload in restored.items()} == {
            name: digest for name, digest in specification["members"].items() if name != "source.zip"}


def fixture_dependency_cache(workspace, scope):
    versions = dependency_versions(scope["PROFILE"])
    for name, version in versions.items():
        metadata = workspace / "candidate" / f"{name.replace('-', '_')}-{version}.dist-info"
        metadata.mkdir(parents=True)
        (metadata / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n", encoding="utf-8")
    upstream = workspace / "upstream/pixelrag-0.dist-info"
    upstream.mkdir(parents=True)
    (upstream / "METADATA").write_text("Name: pixelrag\nVersion: 0\n", encoding="utf-8")
    corpus.write_json(upstream / "direct_url.json", {"vcs_info": {"commit_id": scope["UPSTREAM"]}})
    return upstream


def test_stale_colab_cache_is_skipped_without_reinstalling_over_it(tmp_path):
    scope = {}
    cell = builder.notebook_cell(b"not uploaded", {}, ["part-01"])
    exec(compile(cell.strip().removesuffix("run_document_baseline()"), "cache-metadata", "exec"), scope)
    origin = tmp_path / "origin"
    valid = tmp_path / "valid"
    work = tmp_path / "new"
    work.mkdir()
    root = tmp_path / "bundle"
    lock = root / scope["LOCK"]
    lock.parent.mkdir(parents=True)
    lock.write_bytes((ROOT / scope["LOCK"]).read_bytes())
    corrupt = fixture_dependency_cache(origin, scope)
    fixture_dependency_cache(valid, scope)
    (corrupt / "direct_url.json").write_text(json.dumps({"vcs_info": {"commit_id": "0" * 40}}),
                                             encoding="utf-8")
    scope.update(CONTENT=tmp_path, DOCUMENT_RESTORED_WORKSPACES={"exact": valid})
    resolve = scope["document_dependencies"]
    environment, reused = resolve(work, root, origin, install_missing=False)
    assert reused and str(valid / "candidate") in environment["PYTHONPATH"]
    missing = next((valid / "candidate").glob("transformers-*.dist-info")) / "METADATA"
    missing.write_text("Name: transformers\nVersion: 0\n", encoding="utf-8")
    with pytest.raises(scope["ValidationStopped"], match="document_cached_dependencies_unavailable"):
        resolve(work, root, origin, install_missing=False)
    def install(destination, _root, _env):
        fixture_dependency_cache(destination, scope)
        return destination

    scope["install"] = install
    assert resolve(work, root, origin) == (work, False)
    another = tmp_path / "another"
    another.mkdir()
    environment, reused = resolve(another, root, origin, install_missing=False)
    assert reused and str(work / "candidate") in environment["PYTHONPATH"]


@pytest.mark.parametrize("execution", ["fresh", "invalid_checkpoint", "without_gpu", "interrupted", "no_bundle", "held_out", "paired"])
def test_portable_followup_restores_missing_workspace_and_packages_results(
        restored_upload, visual_source, tmp_path, monkeypatch, execution):
    upload, specification, selection, args, image = restored_upload
    prepared, manifest, _ = visual_source
    cell = builder.notebook_cell(b"original upload", {}, ["part-01", "part-02"])
    scope = {}
    exec(compile(cell.strip().removesuffix("run_document_baseline()"), "portable-followup", "exec"), scope)
    downloads, uploads, installs, stages = [], [], [], []
    missing = "pixelrag-document-ab123_cd"
    if execution == "invalid_checkpoint":
        (tmp_path / missing).mkdir()

    def pick(path):
        uploads.append(path)
        Path(path).write_bytes(upload)

    def hardware_probe(*_args, **_kwargs):
        if execution == "without_gpu":
            raise scope["ValidationStopped"]("hardware_probe_cuda_unavailable")
        return {"gpu": "Tesla T4"}

    def install(workspace, root, env):
        installs.append(workspace)
        fixture_dependency_cache(workspace, scope)
        return scope["candidate_environment"](env, root, workspace)

    def run(work, label, command, env, _timeout):
        stages.append(label)
        assert env["HF_HUB_OFFLINE"] == "1"
        if label == "locked_preflight":
            assert command[-3:] == ["--dependency-profile", scope["PROFILE"], "--preflight"]
            report = work / "locked_preflight.stdout"
            corpus.write_json(report, {"dependency_profile": {"id": scope["PROFILE"], "lock_sha256": scope["LOCK_SHA"]},
                                       "selected_dtype": "float16"})
            return report
        assert "--restored-evidence" in command and not any(flag == "index" for flag in command)
        if execution == "paired":
            assert "--requalified" in command
            assert ("--held-out-2b" if label == "held_out_2b" else "--candidate-4b") in command
        inputs = Path(command[command.index("--inputs") + 1])
        assert runner.read_inputs(inputs, restored_evidence=True)[0] == manifest
        with pytest.raises(ValueError, match="unexpected_corpus_input_members"):
            runner.read_inputs(inputs)
        retrieval = Path(command[command.index("--retrieval") + 1])
        assert (retrieval / "rankings.json").read_bytes() == args[3]
        assert runner.evidence_view(manifest, 5, image, retrieval)[0]["local_page"] == 1
        output = Path(command[command.index("--output") + 1])
        output.mkdir()
        corpus.write_json(output / "q001.json", {"synthetic_fixture": True})
        if label == "contract_retry" and execution == "interrupted":
            raise KeyboardInterrupt
        corpus.write_json(output / "answers.json", {"synthetic_fixture": True})

    monkeypatch.setitem(sys.modules, "google.colab", SimpleNamespace(files=SimpleNamespace(
        upload_file=pick, download=downloads.append,
    )))
    scope.update(CONTENT=tmp_path, runtime_host=lambda _: {}, hardware=hardware_probe, install=install, run=run,
                 model_snapshot=lambda *_: tmp_path / "fixture-model")

    def execute():
        kwargs = ({"candidate_split": "held_out", "requalified_pair": execution == "paired"}
                  if execution in ("held_out", "paired")
                  else {"oracle_selection": selection, "candidate_selection": selection})
        scope["run_document_contract_retry"]("" if execution == "paired" else missing, selection, "a" * 64, b"fixture runner",
            candidate_manifest=json.dumps({"revision": "b" * 40}).encode(),
            restored=None if execution == "no_bundle" else specification, **kwargs)

    execute()
    if execution == "paired":
        assert len(uploads) == len(installs) == 1 and stages == ["locked_preflight", "held_out_2b", "candidate_4b"]
        with ZipFile(downloads[-1]) as archive:
            assert set(archive.namelist()) == {"held-out-2b.zip", "candidate-4b.zip"}
            for name in archive.namelist():
                with ZipFile(io.BytesIO(archive.read(name))) as result:
                    receipt = json.loads(result.read("run.json"))
                    assert receipt["status"] == "completed" and receipt["candidate_split"] == "held_out"
                    assert receipt["generation_dependencies"] == {"id": scope["PROFILE"], "lock_sha256": scope["LOCK_SHA"]}
        return
    if execution == "held_out":
        assert len(uploads) == len(installs) == 1 and stages == ["locked_preflight", "candidate_4b"]
        with ZipFile(downloads[-1]) as archive:
            receipt = json.loads(archive.read("run.json"))
            assert receipt["mode"] == "candidate_4b" and receipt["candidate_split"] == "held_out"
            assert receipt["status"] == "completed"
        return
    if execution in ("fresh", "invalid_checkpoint"):
        execute()
        complete = ["locked_preflight", "oracle", "contract_retry", "candidate_4b"]
        assert len(uploads) == len(installs) == 1 and stages == complete * 2
    elif execution == "interrupted":
        assert len(uploads) == len(installs) == 1 and stages == ["locked_preflight", "oracle", "contract_retry"]
    else:
        assert uploads == installs == stages == []
    with ZipFile(downloads[-1]) as result:
        assert set(result.namelist()) == {"oracle.zip", "contract-retry.zip", "candidate-4b.zip"}
        for filename in result.namelist():
            with ZipFile(io.BytesIO(result.read(filename))) as stage:
                receipt = json.loads(stage.read("run.json"))
                mode = filename[:-4].replace("-", "_")
                if execution in ("fresh", "invalid_checkpoint"):
                    assert receipt["status"] == "completed"
                    assert receipt["restoration_bundle_sha256"] == specification["sha256"]
                    assert receipt["reused_restored_upload"] is receipt["reused_dependency_cache"] is True
                elif execution == "interrupted":
                    if mode == "oracle":
                        assert receipt["status"] == "completed"
                    else:
                        assert receipt["failure_code"] == "interrupted"
                        assert ("generation/q001.json" in stage.namelist()) is (mode == "contract_retry")
                else:
                    expected = ("hardware_probe_cuda_unavailable" if execution == "without_gpu"
                                else "document_resume_workspace_missing_or_invalid")
                    assert stage.namelist() == ["run.json"] and receipt["failure_code"] == expected
    if execution in ("fresh", "interrupted"):
        with pytest.raises(ValueError, match="restored_followup_bundle_mismatch"):
            verifier.verify_and_import_combined(Path(downloads[-1]), tmp_path, prepared, tmp_path / "rejected",
                                                corpus.sha(b"original upload"))
        assert not (tmp_path / "rejected").exists()


def test_resume_preserves_ranked_indexes_and_runs_only_generation(tmp_path, monkeypatch):
    base = b"before timeout"
    cell = builder.notebook_cell(base, {}, ["part-01"])
    scope = {"__name__": "test_driver"}
    exec(compile(cell.strip().removesuffix("run_document_baseline()"), "test-corpus-recovery", "exec"), scope)
    scope["CONTENT"] = tmp_path
    original = tmp_path / "pixelrag-document-ab123_cd"
    retrieval = original / "retrieval"
    part = retrieval / "part-01"
    part.mkdir(parents=True)
    fixture_dependency_cache(original, scope)
    (original / "upload.zip").write_bytes(base)
    (part / "index.faiss").write_bytes(b"synthetic index")
    (part / "embeddings.npy").write_bytes(b"synthetic vectors")
    (retrieval / "query-embeddings.npy").write_bytes(b"synthetic query")
    rank = retrieval / "rankings.json"
    corpus.write_json(rank, {"completed": True, "query_vectors_sha256": corpus.sha(b"synthetic query"),
                             "parts": [{"id": "part-01", "index_sha256": corpus.sha(b"synthetic index"),
                                        "vectors_sha256": corpus.sha(b"synthetic vectors")}]})
    corpus.write_json(original / "retrieval-checkpoint.json", {
        "bundle_sha256": corpus.sha(base), "rankings_sha256": corpus.sha(rank.read_bytes()),
    })
    downloaded = []

    def reject(*_):
        raise AssertionError("Resume must not upload or install")

    monkeypatch.setitem(sys.modules, "google.colab",
                        SimpleNamespace(files=SimpleNamespace(upload_file=reject, download=downloaded.append)))
    scope["hardware"] = lambda *_, **__: {}
    scope["runtime_host"] = lambda _: {}
    def unpack(upload, work):
        assert upload.read_bytes() == base
        lock = work / scope["LOCK"]
        lock.parent.mkdir(parents=True)
        lock.write_bytes((ROOT / scope["LOCK"]).read_bytes())
        return work

    scope["unpack_document_bundle"] = unpack
    scope["install"] = reject
    snapshots, stages = [], []

    def snapshot(_work, _root, _env, generation, _diagnostics):
        assert generation is True
        snapshots.append(generation)
        return tmp_path / "generation-model"

    def run(_work, label, command, env, _timeout):
        assert label == "generation" and env["HF_HUB_OFFLINE"] == "1"
        assert Path(command[command.index("--retrieval") + 1]) == retrieval
        output = Path(command[command.index("--output") + 1])
        output.mkdir()
        corpus.write_json(output / "answers.json", {"fixture": True})
        stages.append(label)

    scope.update(model_snapshot=snapshot, run=run)
    scope["run_document_baseline"](resume=original.name)
    assert snapshots == [True] and stages == ["generation"]
    with ZipFile(downloaded[-1]) as result:
        assert json.loads(result.read("run.json"))["resumed_from"] == original.name
        assert result.read("retrieval/part-01/index.faiss") == b"synthetic index"

    scope.pop("DOCUMENT_RUN_CONTEXT")
    selections = []

    def upload(path):
        selection = Path(path)
        assert selection.name == "selection.json"
        selection.write_bytes(b"synthetic selection")
        selections.append(selection)

    def run_oracle(_work, label, command, env, _timeout):
        assert label == "oracle" and env["HF_HUB_OFFLINE"] == "1"
        assert Path(command[command.index("--retrieval") + 1]) == retrieval
        assert Path(command[command.index("--oracle") + 1]) == selections[-1]
        output = Path(command[command.index("--output") + 1])
        output.mkdir()
        corpus.write_json(output / "answers.json", {"fixture": True})

    scope["run"] = run_oracle
    monkeypatch.setitem(sys.modules, "google.colab",
                        SimpleNamespace(files=SimpleNamespace(upload_file=upload, download=downloaded.append)))
    scope["run_document_oracle"](resume=original.name)
    assert snapshots == [True, True] and len(selections) == 1
    with ZipFile(downloaded[-1]) as result:
        receipt = json.loads(result.read("run.json"))
        assert receipt["status"] == "completed" and receipt["mode"] == "oracle"
        assert receipt["resumed_from"] == original.name and receipt["reused_dependency_cache"] is True
        assert set(result.namelist()) == {"run.json", "generation/answers.json"}

    (original / "candidate").rename(original / "discarded-candidate-fixture")
    scope["run_document_oracle"](resume=original.name)
    with ZipFile(downloaded[-1]) as result:
        assert json.loads(result.read("run.json"))["failure_code"] == "document_cached_dependencies_unavailable"
        assert len(selections) == 1
    (part / "index.faiss").write_bytes(b"changed index")
    with pytest.raises(scope["ValidationStopped"], match="document_checkpoint_artifact_mismatch"):
        scope["document_checkpoint"](original)


def test_vlm_snapshot_failure_still_packages_verified_rankings(tmp_path, monkeypatch):
    scope = {"__name__": "test_driver"}
    cell = builder.notebook_cell(b"fixture", {}, ["part-01"])
    exec(compile(cell.strip().removesuffix("run_document_baseline()"), "test-retrieval-first", "exec"), scope)
    downloaded = []
    monkeypatch.setitem(sys.modules, "google.colab", SimpleNamespace(files=SimpleNamespace(
        upload_file=lambda _path: None, download=downloaded.append,
    )))
    scope.update(CONTENT=tmp_path, hardware=lambda *_, **__: {}, unpack_document_bundle=lambda _upload, work: work,
                 install=lambda _work, _root, env: env)
    snapshots = []

    def snapshot(work, _root, _env, generation, _diagnostics):
        snapshots.append(generation)
        if generation:
            assert (work / "retrieval-checkpoint.json").is_file()
            raise scope["ValidationStopped"]("vlm_snapshot_unavailable")
        return work / "embedding-model"

    def run(_work, label, command, _env, _timeout):
        assert label == "retrieval"
        retrieval = Path(command[command.index("--output") + 1])
        part = retrieval / "part-01"
        part.mkdir(parents=True)
        (part / "index.faiss").write_bytes(b"fixture index")
        (part / "embeddings.npy").write_bytes(b"fixture vectors")
        (retrieval / "query-embeddings.npy").write_bytes(b"fixture query")
        corpus.write_json(retrieval / "rankings.json", {
            "completed": True, "query_vectors_sha256": corpus.sha(b"fixture query"),
            "parts": [{"id": "part-01", "index_sha256": corpus.sha(b"fixture index"),
                       "vectors_sha256": corpus.sha(b"fixture vectors")}],
        })

    scope.update(model_snapshot=snapshot, run=run)
    scope["run_document_baseline"]()
    assert snapshots == [False, True]
    with ZipFile(downloaded[-1]) as result:
        receipt = json.loads(result.read("run.json"))
        assert receipt["status"] == "stopped" and receipt["failure_code"] == "vlm_snapshot_unavailable"
        assert receipt["retrieval_checkpoint_sha256"] == corpus.sha(result.read("rankings.json"))
        assert result.read("retrieval/part-01/index.faiss") == b"fixture index"
        assert "generation/answers.json" not in result.namelist()


@pytest.mark.parametrize("include_candidate", [False, True])
def test_combined_followups_download_once_and_keep_independent_receipts(visual_source, tmp_path, monkeypatch, include_candidate):
    prepared, _, _ = visual_source
    cell = builder.notebook_cell(b"fixture", {}, ["part-01"])
    scope = {}
    exec(compile(cell.strip().removesuffix("run_document_baseline()"), "combined-followups", "exec"), scope)
    origin = tmp_path / "pixelrag-document-ab123_cd"
    (origin / "retrieval").mkdir(parents=True)
    (origin / "retrieval/rankings.json").write_bytes(b"frozen rankings")
    (origin / "baseline").mkdir()
    (origin / "baseline/answers.json").write_bytes(b"frozen answers")
    downloaded, stages = [], []
    monkeypatch.setitem(sys.modules, "google.colab", SimpleNamespace(files=SimpleNamespace(download=downloaded.append)))

    def unpack(_upload, workspace):
        (workspace / "notebooks").mkdir()
        return workspace

    def run(_work, label, command, env, _timeout):
        assert env["HF_HUB_OFFLINE"] == "1"
        stages.append(label)
        if label == "oracle":
            assert "--oracle" in command
            raise scope["ValidationStopped"]("oracle_fixture_failure")
        output = Path(command[command.index("--output") + 1])
        output.mkdir()
        if label == "candidate_4b":
            assert "--candidate-4b" in command and "--download-candidate" in command
            assert Path(command[command.index("--snapshot") + 1]).name == "a" * 40
            corpus.write_json(output / "q001.json", {"partial_fixture": True})
            raise scope["ValidationStopped"]("candidate_4b_candidate_needs_13_5_gib_free_vram")
        assert "--contract-retry" in command
        corpus.write_json(output / "answers.json", {"fixture": True})

    scope.update(CONTENT=tmp_path, hardware=lambda *_, **__: {}, runtime_host=lambda _: {},
                 document_checkpoint=lambda path: path / "retrieval",
                 unpack_document_bundle=unpack, document_dependencies=lambda *_, **kw: ({}, not kw["install_missing"]),
                 model_snapshot=lambda *_: tmp_path, run=run)
    selection = {"ranking_sha256": corpus.sha(b"frozen rankings"), "selection": {"q001": [1]}}
    candidate = {"candidate_manifest": json.dumps({"revision": "a" * 40}).encode(),
                 "candidate_selection": selection} if include_candidate else {}
    scope["run_document_contract_retry"](origin.name, selection, corpus.sha(b"frozen answers"), b"fixture runner",
                                         oracle_selection=selection, **candidate)
    assert stages == ["oracle", "contract_retry", *(["candidate_4b"] if include_candidate else [])]
    assert len(downloaded) == 1
    bundle = corpus.sha(b"fixture")

    def import_retry(archive, _baseline, _prepared, destination, expected, *, mode, expected_restoration):
        with ZipFile(archive) as z:
            assert json.loads(z.read("run.json"))["status"] == "completed"
        assert expected == bundle and mode == "contract_retry" and expected_restoration is None
        destination.mkdir()
        return {"contract_retry_cases": 1}

    monkeypatch.setattr(verifier, "verify_and_import_followup", import_retry)
    output = tmp_path / "imported"
    receipt = verifier.verify_and_import_combined(Path(downloaded[0]), origin, prepared, output, bundle)
    assert receipt["experiments"]["oracle"]["failure_code"] == "oracle_fixture_failure"
    assert receipt["experiments"]["contract_retry"]["status"] == "completed"
    assert (output / "oracle.zip").is_file() and (output / "followups.zip").is_file()
    if include_candidate:
        assert receipt["experiments"]["candidate_4b"]["status"] == "stopped"
        assert receipt["experiments"]["candidate_4b"]["failure_code"] == "candidate_4b_candidate_needs_13_5_gib_free_vram"
        with ZipFile(output / "candidate-4b.zip") as partial:
            assert json.loads(partial.read("generation/q001.json")) == {"partial_fixture": True}
    with pytest.raises(ValueError, match="combined_followup_scope_mismatch"):
        verifier.verify_and_import_combined(Path(downloaded[0]), origin, prepared, tmp_path / "rejected", "0" * 64)
    assert not (tmp_path / "rejected").exists()


@pytest.mark.parametrize(("failure", "code"), [
    (ValueError("candidate_needs_13_5_gib_free_vram"), "candidate_needs_13_5_gib_free_vram"),
    (runner.ProbeError("experiment_dependency_profile_mismatch"), "experiment_dependency_profile_mismatch"),
    (ValueError("private document fixture text"), "unexpected_child_failure"),
])
def test_generation_cli_exports_only_safe_diagnostics(monkeypatch, capsys, failure, code):
    monkeypatch.setattr(sys, "argv", ["runner", "generate", "--inputs", "unused", "--snapshot", "unused",
                                     "--output", "unused", "--retrieval", "unused"])

    def fail(*_, **__):
        raise failure

    monkeypatch.setattr(runner, "run_generation", fail)
    assert runner.main() == 1
    result = capsys.readouterr()
    assert json.loads(result.out) == {"code": code, "stage": "generate"} and not result.err


def test_combined_import_retries_windows_sharing_without_overwriting(tmp_path, monkeypatch):
    verified, destination = tmp_path / "staged", tmp_path / "result"
    verified.mkdir()
    rename = type(verified).rename
    calls = []

    def busy_then_success(path, target):
        calls.append(target)
        if len(calls) < 3:
            error = PermissionError("fixture")
            error.winerror = 32
            raise error
        return rename(path, target)

    monkeypatch.setattr(type(verified), "rename", busy_then_success)
    monkeypatch.setattr(verifier.time, "sleep", lambda _: None)
    verifier.publish_combined_import(verified, destination)
    assert destination.is_dir() and len(calls) == 3
    with pytest.raises(ValueError, match="followup_destination_exists"):
        verifier.publish_combined_import(verified, destination)
    assert len(calls) == 3


def test_independent_merge_and_cpu_replay(visual_source, tmp_path):
    prepared, manifest, questions = visual_source
    query = np.eye(1, 2048, dtype=np.float32)
    rows = np.eye(6, 2048, dtype=np.float32)
    rows[4] = query[0]
    rows[0] = -query[0]
    indexes, details, payloads = [], [], {}
    for part, vectors in zip(manifest["parts"], (rows[:4], rows[4:]), strict=True):
        pages = [{"row": row, "page_number": row + 1, "image": {
            "path": f"pages/page-{row + 1}.png", "sha256": "a" * 64, "width": 2, "height": 2,
        }} for row in range(len(vectors))]
        index = faiss.IndexFlatIP(2048)
        index.add(vectors)
        serialized = faiss.serialize_index(index).tobytes()
        encoded = array_bytes(vectors)
        prefix = f"retrieval/{part['id']}"
        payloads.update({f"{prefix}/index.faiss": serialized, f"{prefix}/embeddings.npy": encoded})
        indexes.append(runner.PartIndex(part["id"], part["original_first"], pages, index))
        details.append({"id": part["id"], "pages": pages, "render_wall_seconds": 2.0,
                        "image_embeddings": [fixture_measurement()] * len(pages),
                        "index_sha256": corpus.sha(serialized), "vectors_sha256": corpus.sha(encoded)})
    merged = runner.merge_question(indexes, query)
    assert [item["original_page"] for item in merged] == [5, 2, 3, 4, 6]
    assert (merged[0]["part"], merged[0]["local_page"]) == ("part-02", 1)
    query_bytes = array_bytes(query)
    payloads["query-embeddings.npy"] = query_bytes
    versions = verifier.dependency_versions(verifier.CANDIDATE_DEPENDENCY_PROFILE)
    report = {"completed": True, "corpus": manifest, "profile": runner.PROFILE,
              "embedding_revision": verifier.model_pin()["revision"], "upstream_revision": verifier.UPSTREAM_REVISION,
              "snapshot_checksums_verified": True, "labels_used": False, "production_pipeline_verified": False,
              "dependency_profile": verifier.dependency_identity(verifier.CANDIDATE_DEPENDENCY_PROFILE),
              "runtime": {"gpu": "Tesla T4", "torch": versions["torch"], "torchvision": versions["torchvision"],
                          "compute_capability": [7, 5], "selected_dtype": "float16", "python": "3.13.16",
                          "cuda": "13.0", "production_python_312_profile_validated": False},
              "model_load": fixture_measurement(10), "parts": details, "query_vectors_sha256": corpus.sha(query_bytes),
              "queries": [{**questions[0], "hits": merged, "query_embedding": fixture_measurement(2),
                           "faiss_wall_seconds": 0.001}]}
    assert verifier.verify_rankings(json.dumps(report).encode(), manifest, questions, payloads)[1]["q001"] == merged
    corpus.write_json(prepared / "references.private.json", {"original_sha256": manifest["original_sha256"],
        "references": {"q001": {"split": "development", "category": "fixture", "groups": [[5]],
                                "criteria": ["Synthetic criterion."]}}})
    payloads["rankings.json"] = json.dumps(report).encode()
    valid_digest = corpus.sha(payloads["rankings.json"])
    record = {"status": "stopped", "mode": "retrieved", "bundle_sha256": "b" * 64,
              "retrieval_checkpoint_sha256": valid_digest, "production_pipeline_verified": False,
              "semantic_correctness_verified": False}
    for run_id, digest in (("valid", valid_digest), ("bad", "c" * 64)):
        archive = tmp_path / f"{run_id}.zip"
        with ZipFile(archive, "w") as output:
            for name, data in payloads.items():
                output.writestr(name, data)
            output.writestr("run.json", json.dumps({**record, "retrieval_checkpoint_sha256": digest}))
        imported = tmp_path / run_id
        if run_id == "bad":
            with pytest.raises(ValueError, match="retrieval_checkpoint_unverified"):
                verifier.verify_and_import(archive, prepared, imported, record["bundle_sha256"], retrieval_only=True)
            assert not imported.exists()
        else:
            with pytest.raises(ValueError, match="baseline_archive_lineage_mismatch"):
                verifier.verify_and_import(archive, prepared, imported, record["bundle_sha256"])
            receipt = verifier.verify_and_import(archive, prepared, imported, record["bundle_sha256"], retrieval_only=True)
            assert receipt["faiss_replay_passed"] and receipt["retrieval_only"]
            metrics = corpus.read_json(imported / "retrieval-metrics.json")
            assert metrics["queries"][0]["hit_at_1"] is True
            assert metrics["performance"]["page_embeddings"]["observations"] == 6
            assert metrics["performance"]["page_embeddings"]["wall_seconds_total"] == 3.0
            assert metrics["performance"]["faiss_search"]["wall_seconds_total"] == 0.001
            assert not (imported / "answers.json").exists()
    report["queries"][0]["hits"][0]["score"] = 0.8
    with pytest.raises(ValueError, match="ranking_replay_mismatch"):
        verifier.verify_rankings(json.dumps(report).encode(), manifest, questions, payloads)


def test_oracle_selection_requires_baseline_hash_and_corpus_page(visual_source, tmp_path):
    _, manifest, _ = visual_source
    rankings = {"q001": []}
    baseline = b"frozen ranking receipt"
    good = tmp_path / "oracle.json"
    corpus.write_json(good, {"ranking_sha256": corpus.sha(baseline), "selection": {"q001": [5, 1]}})
    assert runner.load_selection(good, baseline, manifest, rankings) == {"q001": [5, 1]}
    with pytest.raises(ValueError, match="oracle_ranking_mismatch"):
        runner.load_selection(good, b"changed ranking", manifest, rankings)
    bad = tmp_path / "bad.json"
    corpus.write_json(bad, {"ranking_sha256": corpus.sha(baseline), "selection": {"q001": [0]}})
    with pytest.raises(ValueError, match="invalid_oracle_pages"):
        runner.load_selection(bad, baseline, manifest, rankings)


def test_retry_runs_one_selected_case_with_same_sources(visual_source, tmp_path, monkeypatch):
    prepared, manifest, questions = visual_source
    questions.append({"id": "q002", "query": "Unselected synthetic question."})
    (prepared / "questions.json").write_text(json.dumps(questions), encoding="utf-8")
    mapping = corpus.page_map(manifest)
    hits = [{"rank": page, "original_page": page, "part": mapping[page][0], "local_page": mapping[page][1],
             "score": 0.9 - page * 0.1} for page in range(1, 6)]
    dependencies = {"fixture": True}
    ranking = {"completed": True, "corpus": manifest, "queries": [{**q, "hits": hits} for q in questions],
               "profile": runner.PROFILE, "labels_used": False, "embedding_revision": runner.model_pin()["revision"],
               "upstream_revision": runner.UPSTREAM_REVISION, "snapshot_checksums_verified": True,
               "dependency_profile": dependencies, "parts": [{"id": part["id"], "pages": [{
                   "row": i, "page_number": i + 1, "image": {"path": f"pages/page-{i + 1}.png", "sha256": "f" * 64,
                                                            "width": 1, "height": 1}}
                   for i in range(part["page_count"])]} for part in manifest["parts"]]}
    retrieved = tmp_path / "retrieval"
    retrieved.mkdir()
    corpus.write_json(retrieved / "rankings.json", ranking)
    digest = corpus.sha((retrieved / "rankings.json").read_bytes())
    plan = tmp_path / "plan.json"
    corpus.write_json(plan, {"ranking_sha256": digest, "selection": {"q001": [1, 2, 6]}})
    with pytest.raises(ValueError, match="retry_retrieved_sources_changed"):
        runner.run_generation(prepared, tmp_path, retrieved, tmp_path / "bad", contract_retry=plan)
    plan.unlink()
    corpus.write_json(plan, {"ranking_sha256": digest, "selection": {"q001": [1, 2, 3]}})
    monkeypatch.setattr(runner, "gpu_preflight", lambda: (None, dependencies, {"memory": {"free_gib": 14.5}}))
    monkeypatch.setattr(runner, "measured", lambda _torch, invoke: (invoke(), {}))
    monkeypatch.setattr(runner, "verify_vlm_snapshot", lambda _path: None)
    monkeypatch.setattr(runner, "load_fp16", lambda *_args: (None, None))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(AutoProcessor=None, Qwen3VLForConditionalGeneration=None))
    monkeypatch.setattr(runner, "evidence_view", lambda _manifest, page, *_args: (
        {"original_page": page, "citation_id": str(uuid5(NAMESPACE_URL, str(page)))}, b"fixture"))
    calls = []

    def generate(_torch, _model, _processor, question, evidence, *, system_prompt):
        calls.append((question, [row["original_page"] for row, _ in evidence], system_prompt))
        return '{"content":"Cannot answer from the images.","answer_status":"insufficient_evidence","citation_ids":[]}', {"eos_reached": True}

    monkeypatch.setattr(runner, "generate", generate)
    result = tmp_path / "retry"
    runner.run_generation(prepared, tmp_path, retrieved, result, contract_retry=plan)
    assert calls == [(questions[0]["query"], [1, 2, 3], runner.CONTRACT_RETRY_SYSTEM)]
    report = corpus.read_json(result / "answers.json")
    assert report["mode"] == "contract_retry" and report["prompt"] == runner.CONTRACT_RETRY_PROMPT
    assert report["prompt"] != runner.PROMPT and report["answers"][0]["output_contract_valid"] is True

    snapshots = []
    monkeypatch.setattr(runner, "prepare_candidate_snapshot", lambda path, model, free_gib, *, download:
                        snapshots.append((path, model["model_id"], free_gib, download)))
    candidate, manifest_sha = runner.candidate_pin()
    snapshot = tmp_path / candidate["revision"]
    comparison = tmp_path / "comparison"
    runner.run_generation(prepared, snapshot, retrieved, comparison, candidate_4b=plan, download_candidate=True)
    result = corpus.read_json(comparison / "answers.json")
    assert result["mode"] == runner.CANDIDATE_MODE and result["prompt"] == runner.PROMPT
    assert result["model_file_manifest_sha256"] == manifest_sha and result["model_revision"] == candidate["revision"]
    assert result["answers"][0]["answer"]["model"] == candidate["model_id"]
    assert calls[-1] == (questions[0]["query"], [1, 2, 3], runner.SYSTEM_PROMPT)
    assert snapshots == [(snapshot, candidate["model_id"], 14.5, True)]

    restore = tmp_path / "restored"
    restore.mkdir()
    for filename in ("corpus.json", "questions.json"):
        (restore / filename).write_bytes((prepared / filename).read_bytes())
    retrieved = tmp_path / "paired-retrieval"
    retrieved.mkdir()
    ranking["dependency_profile"] = runner.dependency_identity(runner.CANDIDATE_DEPENDENCY_PROFILE)
    corpus.write_json(retrieved / "rankings.json", ranking)
    pair_plan = tmp_path / "paired-plan.json"
    corpus.write_json(pair_plan, {"ranking_sha256": corpus.sha((retrieved / "rankings.json").read_bytes()),
                                  "selection": {"q001": [1, 2, 3]}})
    profiles = []

    def paired_preflight(profile):
        profiles.append(profile)
        return None, runner.dependency_identity(profile), {"memory": {"free_gib": 14.5}}

    monkeypatch.setattr(runner, "gpu_preflight", paired_preflight)
    for key, mode in (("held_out_2b", runner.HELD_OUT_BASELINE_MODE), ("candidate_4b", runner.CANDIDATE_MODE)):
        output = tmp_path / key
        runner.run_generation(restore, snapshot, retrieved, output, restored_evidence=True, requalified=True,
                              **{key: pair_plan})
        report = corpus.read_json(output / "answers.json")
        assert report["mode"] == mode and report["prompt"] == runner.PROMPT
    assert profiles == [runner.REQUALIFIED_DEPENDENCY_PROFILE] * 2
    assert calls[-1] == calls[-2] == (questions[0]["query"], [1, 2, 3], runner.SYSTEM_PROMPT)


def test_candidate_snapshot_checks_memory_hashes_and_builtin_model_identity(tmp_path, monkeypatch):
    model, _ = runner.candidate_pin()
    assert model["model_id"] == "Qwen/Qwen3-VL-4B-Instruct" and len(model["files"]) == 12
    snapshot = tmp_path / model["revision"]
    monkeypatch.setattr(runner, "prepare_pinned_files", lambda *_: pytest.fail("Unexpected download"))
    with pytest.raises(ValueError, match="candidate_needs_13_5_gib_free_vram"):
        runner.prepare_candidate_snapshot(snapshot, model, 12.0, download=True)
    snapshot.mkdir()
    config = snapshot / "config.json"
    corpus.write_json(config, {"architectures": [model["architecture"]], "model_type": "qwen3_vl"})
    data = config.read_bytes()
    fixture = {**model, "files": [{"path": config.name, "sha256": corpus.sha(data), "size": len(data)}]}
    runner.prepare_candidate_snapshot(snapshot, fixture, 14.5, download=False)
    config.write_bytes(data + b" ")
    with pytest.raises(ValueError, match="snapshot_checksum_mismatch"):
        runner.prepare_candidate_snapshot(snapshot, fixture, 14.5, download=False)
    config.write_bytes(b'{"model_type":"qwen3_vl","auto_map":{"unsafe":true}}')
    fixture["files"][0].update(sha256=corpus.sha(config.read_bytes()), size=config.stat().st_size)
    with pytest.raises(ValueError, match="candidate_snapshot_identity_mismatch"):
        runner.prepare_candidate_snapshot(snapshot, fixture, 14.5, download=False)


def test_answer_checks_selected_citations_and_abstention():
    identifier = "73962feb-94b3-4311-b2e5-d660172f6cda"
    evidence = [{"citation_id": identifier}]
    valid = f'{{"content":"fixture","answer_status":"grounded","citation_ids":["{identifier}"]}}'
    assert runner.validate_answer(valid, evidence, True)["citation_ids"] == [identifier]
    with pytest.raises(ValueError, match="citation"):
        runner.validate_answer(valid, [], True)
    with pytest.raises(ValueError, match="citation"):
        runner.validate_answer(valid.replace("grounded", "insufficient_evidence"), evidence, True)
    with pytest.raises(ValueError, match="generation_no_eos"):
        runner.validate_answer(valid, evidence, False)


def test_vector_verifier_rejects_nonfinite_and_wrong_sizes():
    unit = np.eye(2, 2048, dtype=np.float32)
    assert np.array_equal(verifier.checked_matrix(array_bytes(unit), 2), unit)
    with pytest.raises(ValueError):
        verifier.checked_matrix(array_bytes(unit), 4)
    with pytest.raises(ValueError):
        verifier.checked_matrix(array_bytes(unit)[:-1], 2)
    with pytest.raises(ValueError):
        verifier.checked_matrix(array_bytes(unit * np.nan), 2)


def test_oracle_import_requires_the_same_baseline_and_only_the_offline_selection(visual_source, tmp_path, monkeypatch):
    prepared, manifest, questions = visual_source
    mapping = corpus.page_map(manifest)
    refs = {"original_sha256": manifest["original_sha256"],
            "references": {"q001": {"split": "held_out", "category": "fixture",
                                    "groups": [[6]], "criteria": ["Synthetic criteria."]}}}
    corpus.write_json(prepared / "references.private.json", refs)
    ranking = {"completed": True, "corpus": manifest, "queries": [{**questions[0], "hits": [
        {"rank": page, "original_page": page, "part": mapping[page][0], "local_page": mapping[page][1],
         "score": 0.7 - page * 0.01} for page in range(1, 6)
    ]}], "parts": [{"id": part["id"], "pages": [{"image": {"sha256": "a" * 64}}] * part["page_count"]}
                  for part in manifest["parts"]]}
    rank_bytes = json.dumps(ranking).encode()
    identity = runner.CANDIDATE_DEPENDENCY_PROFILE
    versions = verifier.dependency_versions(identity)
    runtime = {"gpu": "Tesla T4", "compute_capability": [7, 5], "selected_dtype": "float16",
               "torch": versions["torch"], "torchvision": versions["torchvision"], "cuda": "13.0",
               "python": "3.13.16", "production_python_312_profile_validated": False}
    bundle = "a" * 64
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    (baseline / "rankings.json").write_bytes(rank_bytes)
    record = {"status": "completed", "mode": "retrieved", "bundle_sha256": bundle}
    with ZipFile(baseline / "baseline.zip", "w") as archive:
        archive.writestr("run.json", json.dumps(record))
        archive.writestr("rankings.json", rank_bytes)
    corpus.write_json(baseline / "verification.json", {
        "archive_sha256": corpus.sha((baseline / "baseline.zip").read_bytes()), "faiss_replay_passed": True,
    })
    # Index replay is exercised separately. This test isolates oracle lineage and selection.
    monkeypatch.setattr(verifier, "verify_rankings", lambda *_: (ranking, {}))
    citation = str(uuid5(NAMESPACE_URL, f"pixelrag:visual-corpus:{manifest['original_sha256']}:6"))
    source = {"citation_id": citation, "original_page": 6, "part": "part-02", "local_page": 2, "sha256": "a" * 64}
    raw = json.dumps({"answer_status": "grounded", "citation_ids": [citation], "content": "Synthetic answer."})
    row = {"id": "q001", "sources": [source], "raw_output": raw, "answer": runner.validate_answer(raw, [source], True),
           "output_contract_valid": True, "generation": fixture_measurement(3),
           "token_usage": {"input_tokens": 20, "generated_tokens": 15,
                                                          "eos_reached": True, "image_grid_thw": [[1, 2, 2]]}}
    report = {"mode": "oracle", "rankings_sha256": corpus.sha(rank_bytes), "completed": True,
              "dependencies": verifier.dependency_identity(identity), "runtime": runtime, "profile": runner.PROFILE,
              "prompt": runner.PROMPT, "model_revision": runner.pin()["revision"], "snapshot_checksums_verified": True,
              "model_load": fixture_measurement(10),
              "generation_executed": True, "independent_grounding_review_complete": False,
              "application_citations_verified": False, "answers": [row]}

    def hardcopy(path):
        with ZipFile(path, "w") as archive:
            archive.writestr("run.json", json.dumps({**record, "mode": "oracle",
                                                    "production_pipeline_verified": False,
                                                    "semantic_correctness_verified": False}))
            archive.writestr("generation/answers.json", json.dumps(report))
            archive.writestr("generation/q001.json", json.dumps(row))

    good = tmp_path / "oracle.zip"
    hardcopy(good)
    imported = tmp_path / "import"
    assert verifier.verify_and_import_followup(good, baseline, prepared, imported, bundle, mode="oracle")["oracle_cases"] == 1
    metrics = corpus.read_json(imported / "grounding-review.private.json")["performance"]
    assert metrics["generation"]["wall_seconds_p95_nearest_rank"] == 3
    assert metrics["generation"]["peak_reserved_gib"] == 4.2
    source["original_page"] = 5
    bad = tmp_path / "bad-oracle.zip"
    hardcopy(bad)
    with pytest.raises(ValueError, match="generation_sources_changed"):
        verifier.verify_and_import_followup(bad, baseline, prepared, tmp_path / "bad-import", bundle, mode="oracle")


@pytest.mark.parametrize("variation", ["pass", "stopped", "different_inputs", "wrong_lock"])
def test_import_requalified_held_out_pair(visual_source, tmp_path, monkeypatch, variation):
    prepared, manifest, _ = visual_source
    reference_bytes = json.dumps({"references": {"q001": {"category": "fixture", "split": "held_out",
                                                         "criteria": ["Synthetic criterion."], "groups": [[1]]}}}).encode()
    ranks = b"frozen ranking fixture"
    images = {"corpus": manifest, "parts": [{"id": part["id"], "pages": [{"image": {"sha256": "a" * 64}}]
                                             * part["page_count"]} for part in manifest["parts"]]}
    monkeypatch.setattr(verifier, "followup_context", lambda *_args, **_kw: (
        images, ranks, reference_bytes, {"q001": [1]}, "b" * 64))
    profile = runner.REQUALIFIED_DEPENDENCY_PROFILE
    identity = verifier.dependency_identity(profile)
    versions = verifier.dependency_versions(profile)
    runtime = {"gpu": "Tesla T4", "compute_capability": [7, 5], "selected_dtype": "float16",
               "torch": versions["torch"], "torchvision": versions["torchvision"], "cuda": "13.0", "cudnn": 91000,
               "python": "3.13.16", "production_python_312_profile_validated": False, "memory": {"free_gib": 14.4}}
    bundle, restoration = "c" * 64, "d" * 64
    archive = tmp_path / "pair.zip"
    with ZipFile(archive, "w") as pair:
        for mode, model in ((runner.HELD_OUT_BASELINE_MODE, runner.pin()), (runner.CANDIDATE_MODE, runner.candidate_pin()[0])):
            stopped = mode == runner.CANDIDATE_MODE and variation == "stopped"
            receipt = {"mode": mode, "status": "stopped" if stopped else "completed", "bundle_sha256": bundle,
                       "production_pipeline_verified": False, "semantic_correctness_verified": False,
                       "candidate_split": "held_out", "input_mode": "restored_bundle", "restoration_bundle_sha256": restoration,
                       "generation_dependencies": identity, "baseline_answers_sha256": "b" * 64,
                       "locked_preflight": {**runtime, "dependency_profile": identity}}
            if stopped:
                receipt["failure_code"] = "interrupted"
            number = 1
            source = {"citation_id": str(uuid5(NAMESPACE_URL, f"pixelrag:visual-corpus:{manifest['original_sha256']}:{number}")),
                      "original_page": number, "part": "part-01", "local_page": 1, "sha256": "a" * 64}
            draft = json.dumps({"content": "Synthetic answer.", "answer_status": "grounded", "citation_ids": [source["citation_id"]]})
            changed = mode == runner.CANDIDATE_MODE and variation == "different_inputs"
            row = {"id": "q001", "sources": [source], "raw_output": draft, "output_contract_valid": True,
                   "answer": runner.validate_answer(draft, [source], True, model_id=model["model_id"]),
                   "token_usage": {"input_tokens": 21 if changed else 20, "generated_tokens": 2,
                                   "eos_reached": True, "image_grid_thw": [[1, 2, 2]]},
                   "generation": fixture_measurement()}
            generation = {"mode": mode, "completed": True, "rankings_sha256": corpus.sha(ranks), "profile": runner.PROFILE,
                          "runtime": runtime, "dependencies": identity, "prompt": runner.PROMPT, "model_revision": model["revision"],
                          "snapshot_checksums_verified": True, "generation_executed": True,
                          "independent_grounding_review_complete": False, "application_citations_verified": False,
                          "model_load": fixture_measurement(), "answers": [row]}
            if mode == runner.CANDIDATE_MODE:
                generation["model_file_manifest_sha256"] = runner.candidate_pin()[1]
                if variation == "wrong_lock":
                    generation["dependencies"] = verifier.dependency_identity(runner.CANDIDATE_DEPENDENCY_PROFILE)
            payload = io.BytesIO()
            with ZipFile(payload, "w") as single:
                single.writestr("run.json", json.dumps(receipt))
                if not stopped:
                    single.writestr("generation/answers.json", json.dumps(generation))
                    single.writestr("generation/q001.json", json.dumps(row))
            pair.writestr(f"{mode.replace('_', '-')}.zip", payload.getvalue())

    destination = tmp_path / "import"
    args = (archive, tmp_path, prepared, destination, bundle)
    options = {"expected_restoration": restoration, "requalified": True, "expected_reference": corpus.sha(reference_bytes)}
    if variation in ("different_inputs", "wrong_lock"):
        code = "held_out_pair_inputs_changed" if variation == "different_inputs" else "candidate_runtime_provenance_mismatch"
        with pytest.raises(ValueError, match=code):
            verifier.verify_and_import_combined(*args, **options)
        assert not destination.exists()
    else:
        result = verifier.verify_and_import_combined(*args, **options)
        assert result["paired_inputs_verified"] is (variation == "pass")
        assert result["semantic_correctness_verified"] is False
        from document_answer_review import summarize

        baseline_result = destination / runner.HELD_OUT_BASELINE_MODE
        answers = (baseline_result / "answers.json").read_bytes()
        review = corpus.read_json(baseline_result / "review-annotations.private.json")
        review.update(reviewer_kind="assistant", cases={"q001": {"facts": ["supported"], "visual_grounding": "supported",
                                                                  "citations_supported": True, "unsupported_claims": 0}})
        assert summarize(answers, reference_bytes, review)["summary"]["held_out"]["passed"] == 1
        other = json.loads(reference_bytes)
        other["references"]["q002"] = other["references"]["q001"]
        widened_refs = json.dumps(other).encode()
        review["reference_sha256"] = corpus.sha(widened_refs)
        with pytest.raises(ValueError, match="review_held_out_case_coverage_mismatch"):
            summarize(answers, widened_refs, review)
        assert result["experiments"][runner.CANDIDATE_MODE]["status"] == ("stopped" if variation == "stopped" else "completed")


def test_requalified_preparation_requires_stable_patched_pillow_before_packaging(monkeypatch):
    import colab_t4

    for version in ("13.0.0", "13.1.0.dev1", "13.1.0a1", "13.1.0+nightly"):
        monkeypatch.setattr(colab_t4, "dependency_versions", lambda _profile: {"pillow": version})
        with pytest.raises(ValueError, match="stable_patched_pillow_required"):
            followups.qualified_colab_source({})
        with pytest.raises(colab_t4.ProbeError, match="stable_patched_pillow_required"):
            colab_t4.verify_dependencies(colab_t4.REQUALIFIED_DEPENDENCY_PROFILE)


@pytest.mark.parametrize("advisory", [False, True])
def test_qualified_source_audits_exact_staged_lock_before_packaging(tmp_path, monkeypatch, advisory):
    import colab_t4

    name = "services/ai/candidates/cu130-py313-requalification.lock"
    lock = b"synthetic qualified lock"
    digest = corpus.sha(lock)
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_bytes(lock)
    monkeypatch.setattr(followups, "ROOT", tmp_path)
    monkeypatch.setitem(colab_t4.DEPENDENCY_LOCKS, colab_t4.REQUALIFIED_DEPENDENCY_PROFILE, (name, digest))
    monkeypatch.setattr(colab_t4, "dependency_versions", lambda _profile: {"pillow": "13.1.0"})
    checks = []
    monkeypatch.setattr(followups, "check_published_pillow", lambda version, data: checks.append((version, data)))

    def lookup(packages):
        assert packages == [("pillow", "13.1.0"), ("torch", "2.13.0"), ("torch", "2.13.0+cu130")]
        return {"synthetic_advisory": advisory}

    monkeypatch.setattr(followups.runpy, "run_path", lambda _path: {
        "locked_packages": lambda selected: [("pillow", "13.1.0"), ("torch", "2.13.0+cu130")] if selected == path else [],
        "request_batch": lookup, "summarize": lambda _packages, response: [response] if response["synthetic_advisory"] else [],
    })
    staged = builder.zipped_bytes({name: lock}, 0)
    source = {"SOURCE_FILES": ("services/ai/candidates/cu130-py313.lock",), "source_bundle": lambda _files: staged}
    if advisory:
        with pytest.raises(ValueError, match="requalified_lock_has_advisories"):
            followups.qualified_colab_source(source)
    else:
        assert followups.qualified_colab_source(source) == ((name,), (colab_t4.REQUALIFIED_DEPENDENCY_PROFILE, name, digest), staged)
    assert checks == [("13.1.0", lock)]


@pytest.mark.parametrize("variant", ["matched", "different_hash", "wrong_platform", "yanked"])
def test_requalified_preparation_requires_an_official_locked_colab_wheel(monkeypatch, variant):
    digest = "a" * 64
    lock = f"pillow==13.1.0 \\\n    --hash=sha256:{digest}\n".encode()
    wheel = {"packagetype": "bdist_wheel", "yanked": variant == "yanked",
             "filename": "pillow-13.1.0-cp313-cp313-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
             "digests": {"sha256": "b" * 64 if variant == "different_hash" else digest}}
    if variant == "wrong_platform":
        wheel["filename"] = wheel["filename"].replace("x86_64", "aarch64")

    def fetch(url, *, timeout):
        assert url == "https://pypi.org/pypi/Pillow/13.1.0/json" and timeout == 15
        return io.BytesIO(json.dumps({"info": {"version": "13.1.0"}, "urls": [wheel]}).encode())

    monkeypatch.setattr(followups, "urlopen", fetch)
    if variant == "matched":
        followups.check_published_pillow("13.1.0", lock)
    else:
        with pytest.raises(ValueError, match="official_colab_pillow_wheel_not_locked"):
            followups.check_published_pillow("13.1.0", lock)


def test_measurements_reject_invalid_latency_and_inconsistent_gpu_peaks():
    values = verifier.measurements([fixture_measurement(value) for value in range(1, 21)])
    assert values["wall_seconds_median"] == 10.5 and values["wall_seconds_p95_nearest_rank"] == 19
    for value in (float("nan"), -1, True):
        with pytest.raises(ValueError, match="invalid_wall_time"):
            verifier.measurements([fixture_measurement(value)])
    measurement = fixture_measurement()
    measurement["memory_after"]["peak_reserved_gib"] = 15.0
    with pytest.raises(ValueError, match="invalid_gpu_memory_measurement"):
        verifier.measurements([measurement])


def test_retry_selection_excludes_held_out_and_valid_answers(visual_source, tmp_path, monkeypatch):
    prepared, manifest, questions = visual_source
    questions.extend({"id": identifier, "query": "Synthetic question " + identifier} for identifier in ("q002", "q003"))
    (prepared / "questions.json").write_text(json.dumps(questions), encoding="utf-8")
    corpus.write_json(prepared / "references.private.json", {"original_sha256": manifest["original_sha256"],
        "references": {q["id"]: {"split": "held_out" if q["id"] == "q002" else "development",
                                 "category": "fixture", "groups": [[1]], "criteria": ["Fixture."]} for q in questions}})
    answers = [{"id": item["id"], "output_contract_valid": item["id"] == "q003"} for item in questions]
    rank = b"fixture ranks"
    answer_bytes = json.dumps({"answers": answers}).encode()
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    (baseline / "rankings.json").write_bytes(rank)
    record = {"status": "completed", "mode": "retrieved", "bundle_sha256": "b" * 64}
    bundle = baseline / "baseline.zip"
    with ZipFile(bundle, "w") as archive:
        archive.writestr("run.json", json.dumps(record))
        archive.writestr("rankings.json", rank)
        archive.writestr("generation/answers.json", answer_bytes)
        for row in answers:
            archive.writestr(f"generation/{row['id']}.json", json.dumps(row))
    corpus.write_json(baseline / "verification.json", {"archive_sha256": corpus.sha(bundle.read_bytes()),
                                                       "faiss_replay_passed": True})
    ranking = {row["id"]: [{"original_page": number} for number in range(1, 6)] for row in answers}
    monkeypatch.setattr(verifier, "verify_rankings", lambda *_: ({}, ranking))
    monkeypatch.setattr(verifier, "check_answer_rows", lambda *_, **_kwargs: {})
    *_, selected, digest = verifier.followup_context(baseline, prepared, record["bundle_sha256"], mode="contract_retry")
    assert selected == {"q001": [1, 2, 3]} and digest == corpus.sha(answer_bytes)
    *_, candidate, candidate_digest = verifier.followup_context(baseline, prepared, record["bundle_sha256"],
                                                                 mode=runner.CANDIDATE_MODE)
    assert list(candidate) == ["q001", "q003"] and candidate_digest == digest
    *_, held_out, held_out_digest = verifier.followup_context(baseline, prepared, record["bundle_sha256"],
        mode=runner.CANDIDATE_MODE, candidate_split="held_out")
    assert held_out == {"q002": [1, 2, 3]} and held_out_digest == digest

    archive = tmp_path / "held-out.zip"
    stop = {"status": "stopped", "mode": runner.CANDIDATE_MODE, "candidate_split": "held_out",
            "input_mode": "restored_bundle", "restoration_bundle_sha256": "a" * 64, "failure_code": "interrupted",
            "bundle_sha256": record["bundle_sha256"], "production_pipeline_verified": False,
            "semantic_correctness_verified": False}
    reference_sha = corpus.sha((prepared / "references.private.json").read_bytes())
    for case in ("q001", "q002"):
        with ZipFile(archive, "w") as exported:
            exported.writestr("run.json", json.dumps(stop))
            exported.writestr(f"generation/{case}.json", "{}")
        destination = tmp_path / "held-out"
        args = (archive, baseline, prepared, destination, record["bundle_sha256"])
        with pytest.raises(ValueError, match="held_out_reference_changed"):
            verifier.verify_and_import_followup(*args, mode=runner.CANDIDATE_MODE, candidate_split="held_out")
        with pytest.raises(ValueError):
            verifier.verify_and_import_followup(*args, mode=runner.CANDIDATE_MODE, expected_restoration="a" * 64)
        options = {"mode": runner.CANDIDATE_MODE, "candidate_split": "held_out", "expected_restoration": "a" * 64,
                   "expected_reference": reference_sha}
        if case == "q001":
            with pytest.raises(ValueError):
                verifier.verify_and_import_followup(*args, **options)
            assert not destination.exists()
        else:
            imported = verifier.verify_and_import_followup(*args, **options)
            assert imported["status"] == "stopped" and imported["failure_code"] == "interrupted"
            assert (destination / "candidate_4b.zip").read_bytes() == archive.read_bytes()
            assert not (destination / "answers.json").exists()


def test_grounding_review_checks_every_criterion_and_never_upgrades_invalid_answers():
    from document_answer_review import summarize, template

    cases = [{"id": f"q{i:03d}", "output_contract_valid": i != 3,
              "answer": {"answer_status": "grounded" if i != 2 else "insufficient_evidence"}} for i in (1, 2, 3)]
    data = json.dumps({"completed": True, "mode": "retrieved", "answers": cases}).encode()
    refs = json.dumps({"references": {item["id"]: {"groups": [[1]] if item["id"] != "q002" else [],
                                                   "criteria": ["Synthetic check."], "split": "held_out",
                                                   "category": "fixture"} for item in cases}}).encode()
    record = template(data, refs)
    record["reviewer_kind"] = "assistant"
    with pytest.raises(ValueError, match="invalid_review_criteria"):
        summarize(data, refs, record)
    for item in record["cases"].values():
        item.update(facts=["supported"], visual_grounding="supported", citations_supported=True, unsupported_claims=0)
    record["cases"]["q002"]["visual_grounding"] = "not_needed"
    record["cases"]["q001"]["unsupported_claims"] = 1
    result = summarize(data, refs, record)
    assert result["summary"]["held_out"]["passed"] == 1
    assert result["summary"]["held_out"]["correct_abstentions"] == 1
    assert result["summary"]["held_out"]["unsupported_claims"] == 1
    assert result["automatic_semantic_validation"] is False
    assert [row["verdict"] for row in result["cases"]] == ["failed", "appropriately_abstained", "failed"]
    with pytest.raises(ValueError, match="review_provenance_mismatch"):
        summarize(data + b" ", refs, record)


def test_verdicts_separate_complete_evidence_and_retrieval_gaps(visual_source):
    from document_answer_review import summarize, template

    _, manifest, questions = visual_source
    questions.append({"id": "q002", "query": "Locate a different synthetic fact."})
    mapping = corpus.page_map(manifest)
    hits = [{"rank": page, "original_page": page, "part": mapping[page][0], "local_page": mapping[page][1],
             "score": 0.9 - page * 0.1} for page in range(1, 6)]
    ranking = json.dumps({"completed": True, "corpus": manifest,
                          "queries": [{**question, "hits": hits} for question in questions]}).encode()
    refs = json.dumps({"original_sha256": manifest["original_sha256"], "references": {
        question["id"]: {"split": "development", "category": "fixture", "groups": [[page]], "criteria": ["Fixture."]}
        for question, page in zip(questions, (1, 6), strict=True)}}).encode()
    answers = json.dumps({"completed": True, "mode": "retrieved", "rankings_sha256": corpus.sha(ranking),
                          "answers": [{"id": question["id"], "output_contract_valid": True,
                                       "answer": {"answer_status": "grounded"}} for question in questions]}).encode()
    review = template(answers, refs)
    review["reviewer_kind"] = "assistant"
    review["cases"]["q001"].update(facts=["omitted"], visual_grounding="partial", citations_supported=True, unsupported_claims=0)
    review["cases"]["q002"].update(facts=["wrong"], visual_grounding="partial", citations_supported=False, unsupported_claims=1)
    combined = summarize(answers, refs, review, rankings_raw=ranking)
    assert [row["verdict"] for row in combined["cases"]] == ["incomplete", "failed"]
    assert combined["summary"]["overall"]["nonpassing_with_complete_retrieval_evidence"] == 1
    assert combined["summary"]["overall"]["nonpassing_with_retrieval_gap"] == 1
    with pytest.raises(ValueError, match="review_rankings_mismatch"):
        summarize(answers, refs, review, rankings_raw=ranking + b" ")
