"""CPU checks for the one-upload corpus path and private result verifier."""

import importlib.util
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import faiss
import numpy as np
import pytest

from test_document_corpus import corpus, source

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / path) for path in ("notebooks", "evaluation")]
import colab_document_eval as runner


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load_tool("prepare-document-colab")
verifier = load_tool("verify-document-evaluation")


def array_bytes(matrix):
    stream = io.BytesIO()
    np.save(stream, matrix, allow_pickle=False)
    return stream.getvalue()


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


def test_independent_merge_and_cpu_replay(visual_source):
    _, manifest, questions = visual_source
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
        details.append({"id": part["id"], "pages": pages, "image_embeddings": [{}] * len(pages),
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
              "parts": details, "query_vectors_sha256": corpus.sha(query_bytes), "queries": [{**questions[0], "hits": merged}]}
    assert verifier.verify_rankings(json.dumps(report).encode(), manifest, questions, payloads)[1]["q001"] == merged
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
