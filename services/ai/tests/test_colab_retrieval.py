"""Real FAISS/PDF mechanics with explicit synthetic vectors; never semantic evidence."""
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

import faiss
import numpy as np
import pytest

from pixelrag_ai.errors import EngineError

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "notebooks"))
try:
    retrieval = importlib.import_module("colab_retrieval")
finally:
    sys.path.pop(0)


def pages_fixture(count=20):
    """Canonical parser/index metadata only; these are not retrieved notes pages."""
    return [
        {"row": number - 1, "page_number": number,
         "image": {"path": f"pages/page-{number}.png", "sha256": hashlib.sha256(str(number).encode()).hexdigest(),
                   "width": 834, "height": 834}}
        for number in range(1, count + 1)
    ]


def synthetic_vectors():
    """Give arbitrary pages a known score order to test mappings, not visual semantics."""
    scores = np.linspace(-0.8, 0.8, 20, dtype=np.float32)
    # Page 7 is deliberately fifth, rather than a special-cased top hit.
    for row, score in zip([11, 2, 18, 0, 6], [0.99, 0.98, 0.97, 0.96, 0.95], strict=True):
        scores[row] = score
    vectors = np.zeros((20, 2048), dtype=np.float32)
    for row, score in enumerate(scores):
        vectors[row, 0] = score
        vectors[row, row + 1] = np.sqrt(1 - score * score)
    query = np.zeros((1, 2048), dtype=np.float32)
    query[0, 0] = 1
    return vectors, query


def synthetic_report():
    """A report fixture containing real FAISS mechanics, not real model evidence."""
    pages = pages_fixture()
    vectors, query = synthetic_vectors()
    hits = retrieval.search(retrieval.build_index(vectors, pages), pages, query)
    return {
        "schema_version": 1, "completed": True,
        "pdf": {"page_count": 20, "sha256": hashlib.sha256(b"synthetic fixture PDF identity").hexdigest()},
        "pages": pages, "semantic_metrics_evaluated": False,
        "queries": [
            {"id": "ll", "query": "Find an LL rotation diagram", "hits": hits},
            {"id": "rr", "query": "Find an RR rotation diagram", "hits": copy.deepcopy(hits)},
        ],
    }


def test_actual_faiss_20_row_ranking_preserves_original_pdf_page_numbers():
    pages = pages_fixture()
    vectors, query = synthetic_vectors()
    index = retrieval.build_index(vectors, pages)
    assert isinstance(index, faiss.IndexFlatIP)
    assert index.ntotal == 20 and index.d == 2048
    restored = faiss.deserialize_index(faiss.serialize_index(index))
    hits = retrieval.search(restored, pages, query, top_k=5)
    assert [hit["page_number"] for hit in hits] == [12, 3, 19, 1, 7]
    assert [hit["row"] for hit in hits] == [11, 2, 18, 0, 6]
    assert [hit["rank"] for hit in hits] == [1, 2, 3, 4, 5]
    assert [hit["score"] for hit in hits] == pytest.approx([0.99, 0.98, 0.97, 0.96, 0.95])
    for hit in hits:
        assert hit["image"] == pages[hit["row"]]["image"]


def test_evaluation_labels_cannot_change_index_bytes_or_ranked_results():
    pages = pages_fixture()
    vectors, query = synthetic_vectors()
    index = retrieval.build_index(vectors, pages)
    before = faiss.serialize_index(index).tobytes()
    hits = retrieval.search(index, pages, query)
    immutable_hits = copy.deepcopy(hits)
    metrics = retrieval.evaluate_hits(hits, [7])
    assert metrics["evaluated"] is True
    assert metrics["hit_at_1"] is False and metrics["hit_at_3"] is False and metrics["hit_at_5"] is True
    assert metrics["reciprocal_rank_at_5"] == pytest.approx(0.2)
    other_labels = retrieval.evaluate_hits(hits, [12])
    assert other_labels["hit_at_1"] is True
    assert hits == immutable_hits == retrieval.search(index, pages, query)
    assert faiss.serialize_index(index).tobytes() == before


def test_multi_page_recall_uses_all_ground_truth_pages_as_denominator():
    vectors, query = synthetic_vectors()
    pages = pages_fixture()
    hits = retrieval.search(retrieval.build_index(vectors, pages), pages, query)
    metrics = retrieval.evaluate_hits(hits, [7, 19])
    assert metrics["hit_at_1"] is False
    assert metrics["hit_at_3"] is True and metrics["hit_at_5"] is True
    assert metrics["recall_at_1"] == 0
    assert metrics["recall_at_3"] == pytest.approx(0.5)
    assert metrics["recall_at_5"] == 1
    assert metrics["reciprocal_rank_at_5"] == pytest.approx(1 / 3)


def test_unlabelled_rotation_query_remains_pending_instead_of_fake_failure():
    vectors, query = synthetic_vectors()
    pages = pages_fixture()
    hits = retrieval.search(retrieval.build_index(vectors, pages), pages, query)
    metrics = retrieval.evaluate_hits(hits, [])
    assert metrics["evaluated"] is False
    for key in ("hit_at_1", "hit_at_3", "hit_at_5", "recall_at_1", "recall_at_3", "recall_at_5", "reciprocal_rank_at_5"):
        assert metrics[key] is None


@pytest.mark.parametrize("kind", ["zero", "nan", "wrong_dimension", "partial_coverage"])
def test_index_rejects_invalid_or_incomplete_embeddings(kind):
    vectors, _ = synthetic_vectors()
    if kind == "zero":
        vectors[8] = 0
    elif kind == "nan":
        vectors[8, 0] = np.nan
    elif kind == "wrong_dimension":
        vectors = vectors[:, :4]
    else:
        vectors = vectors[:-1]
    with pytest.raises((ValueError, RuntimeError, EngineError)):
        retrieval.build_index(vectors, pages_fixture())


@pytest.mark.parametrize("kind", ["duplicate_row", "duplicate_page", "missing_page", "traversal", "wrong_image_page", "bad_hash", "bad_dimensions"])
def test_index_rejects_corrupt_page_mapping_before_search(kind):
    pages = pages_fixture()
    if kind == "duplicate_row":
        pages[3]["row"] = 2
    elif kind == "duplicate_page":
        pages[3]["page_number"] = 3
    elif kind == "missing_page":
        pages[3]["page_number"] = 23
    elif kind == "traversal":
        pages[3]["image"]["path"] = "../private.png"
    elif kind == "wrong_image_page":
        pages[3]["image"]["path"] = "pages/page-7.png"
    elif kind == "bad_hash":
        pages[3]["image"]["sha256"] = "not-a-hash"
    else:
        pages[3]["image"]["width"] = 0
    vectors, _ = synthetic_vectors()
    with pytest.raises((ValueError, RuntimeError, EngineError)):
        retrieval.build_index(vectors, pages)


def test_search_rejects_metadata_not_covering_persisted_index():
    vectors, query = synthetic_vectors()
    pages = pages_fixture()
    index = retrieval.build_index(vectors, pages)
    with pytest.raises((ValueError, RuntimeError, EngineError)):
        retrieval.search(index, pages[:-1], query)


@pytest.mark.parametrize("kind", ["zero", "nan", "wrong_dimension"])
def test_search_rejects_invalid_query_vector_before_returning_hits(kind):
    vectors, query = synthetic_vectors()
    pages = pages_fixture()
    index = retrieval.build_index(vectors, pages)
    if kind == "zero":
        query[:] = 0
    elif kind == "nan":
        query[0, 0] = np.nan
    else:
        query = query[:, :4]
    with pytest.raises((ValueError, RuntimeError, EngineError)):
        retrieval.search(index, pages, query)


def test_real_renderer_processes_all_20_pdf_pages_with_complete_mapping(tmp_path):
    from test_engine import pdf_bytes
    source = tmp_path / "source.bin"
    source.write_bytes(pdf_bytes(pages=20))
    output = tmp_path / "result"
    pages, provenance = retrieval.render_pages(source, output, expected_pages=20)
    assert len(pages) == 20
    assert [page["row"] for page in pages] == list(range(20))
    assert [page["page_number"] for page in pages] == list(range(1, 21))
    assert hashlib.sha256(source.read_bytes()).hexdigest() in provenance.values()
    for page in pages:
        image = output / page["image"]["path"]
        assert image.is_file() and image.read_bytes().startswith(b"\x89PNG")
        assert page["image"]["sha256"] == hashlib.sha256(image.read_bytes()).hexdigest()
        assert page["image"]["width"] > 0 and page["image"]["height"] > 0


def test_wrong_pdf_page_count_fails_instead_of_claiming_all_20_indexed(tmp_path):
    from test_engine import pdf_bytes
    source = tmp_path / "source.bin"
    source.write_bytes(pdf_bytes(pages=2))
    with pytest.raises((ValueError, RuntimeError, EngineError)):
        retrieval.render_pages(source, tmp_path / "result", expected_pages=20)


@pytest.mark.parametrize("injection", ["relevant_pages", "expected_page", "answer"])
def test_query_input_rejects_labels_or_expected_answer_injection(injection):
    queries = [{"id": "ll", "query": "Find an LL rotation diagram", injection: [7]}]
    with pytest.raises(retrieval.ProbeError, match="injected_labels"):
        retrieval.validate_queries(queries)


def test_evaluation_report_scores_only_annotated_queries_and_preserves_raw_hits():
    report = synthetic_report()
    before = copy.deepcopy(report)
    evaluated = retrieval.evaluate_report(report, {"ll": [7]})
    assert report == before
    assert [item["hits"] for item in evaluated["queries"]] == [item["hits"] for item in before["queries"]]
    summary = evaluated["evaluation_summary"]
    assert summary["labelled_queries"] == 1 and summary["total_queries"] == 2
    assert summary["pending_query_ids"] == ["rr"]
    assert summary["means"]["recall_at_5"] == 1
    assert summary["means"]["reciprocal_rank_at_5"] == pytest.approx(0.2)
    assert summary["labels_used_for_index_or_search"] is False
    assert evaluated["queries"][1]["evaluation"]["hit_at_5"] is None
    assert evaluated["semantic_metrics_evaluated"] is True


@pytest.mark.parametrize("labels,code", [({"unknown": [7]}, "unknown_labelled_query"), ({"ll": [21]}, "ground_truth_page_out_of_range")])
def test_report_rejects_unknown_query_or_out_of_document_page_labels(labels, code):
    report = synthetic_report()
    with pytest.raises(retrieval.ProbeError, match=code):
        retrieval.evaluate_report(report, labels)


def test_preview_bytes_checks_page_path_and_checksum_before_display(tmp_path):
    content = b"explicit preview integrity fixture; not a notes image"
    directory = tmp_path / "pages"
    directory.mkdir()
    (directory / "page-4.png").write_bytes(content)
    hit = {"page_number": 4, "image": {"path": "pages/page-4.png", "sha256": hashlib.sha256(content).hexdigest()}}
    assert retrieval.preview_bytes(tmp_path, hit) == content
    (directory / "page-4.png").write_bytes(b"tampered")
    with pytest.raises(retrieval.ProbeError, match="checksum_mismatch"):
        retrieval.preview_bytes(tmp_path, hit)
    hit["image"]["path"] = "../private.png"
    with pytest.raises(retrieval.ProbeError, match="unsafe_preview_path"):
        retrieval.preview_bytes(tmp_path, hit)


@pytest.mark.parametrize("stop_early", [False, True])
def test_all_page_orchestration_with_explicit_gpu_doubles_never_publishes_partial_results(tmp_path, monkeypatch, stop_early):
    """Actual CPU PDF/FAISS/file flow; GPU/model/timing doubles prove no semantics."""
    import json
    from types import SimpleNamespace
    from test_engine import pdf_bytes
    source = tmp_path / "parser-fixture.bin"
    source.write_bytes(pdf_bytes(pages=20))
    calls = {"images": [], "queries": [], "loads": 0}

    class FixtureEmbedder:
        def __init__(self, settings):
            pass

        def _load(self):
            calls["loads"] += 1

        def images(self, paths):
            number = int(paths[0].stem.split("-")[-1])
            if stop_early and number == 11:
                raise retrieval.ProbeError("explicit_fixture_stop")
            calls["images"].append(number)
            vector = np.zeros((1, 2048), np.float32)
            vector[0, number - 1] = 1
            return vector

        def query(self, text):
            calls["queries"].append(text)
            vector = np.zeros((1, 2048), np.float32)
            vector[0, 11] = 1  # Arbitrary parser/index fixture, no LL semantics.
            return vector

    memory = {"free_gib": 0, "peak_allocated_gib": 0, "peak_reserved_gib": 0}
    def fixture_measured(torch, operation):
        return operation(), {"wall_seconds": 0, "memory_before": dict(memory), "memory_after": dict(memory)}

    monkeypatch.setattr(retrieval, "runtime_modules", lambda: (SimpleNamespace(), SimpleNamespace()))
    monkeypatch.setattr(retrieval, "preflight", lambda *args: {"profile": "explicit-test-double"})
    monkeypatch.setattr(retrieval, "check_model_imports", lambda: None)
    monkeypatch.setattr(retrieval, "verify_snapshot", lambda path: None)
    monkeypatch.setattr(retrieval, "verify_upstream", lambda: None)
    monkeypatch.setattr(retrieval, "ColabFP16Embedder", FixtureEmbedder)
    monkeypatch.setattr(retrieval, "measured", fixture_measured)
    monkeypatch.setattr(retrieval, "verify_dependencies", lambda: retrieval.dependency_identity())
    monkeypatch.setattr(retrieval.importlib.metadata, "version", lambda name: "explicit-test-double")
    output = tmp_path / "result"
    questions = [{"id": f"q{n}", "query": f"Mechanics fixture query {n}"} for n in range(5)]
    if stop_early:
        with pytest.raises(retrieval.ProbeError, match="explicit_fixture_stop"):
            retrieval.run(tmp_path / "unused-model", source, questions, output)
        assert calls["images"] == list(range(1, 11))
        assert not (output / "retrieval.json").exists() and not (output / "index.faiss").exists()
        assert json.loads((output / "progress.json").read_text())["embedded_pages"] == 10
    else:
        result = retrieval.run(tmp_path / "unused-model", source, questions, output)
        assert calls["images"] == list(range(1, 21)) and calls["loads"] == 1
        assert len(calls["queries"]) == 5
        assert result["page_vector_shape"] == [20, 2048]
        assert result["labels_used_for_index_or_search"] is False and result["semantic_metrics_evaluated"] is False
        assert all(query["hits"][0]["page_number"] == 12 for query in result["queries"])
        assert json.loads((output / "retrieval.json").read_text())["completed"] is True
        assert (output / "index.faiss").is_file() and (output / "embeddings.npz").is_file()


def test_equal_faiss_scores_use_deterministic_original_page_order():
    pages = pages_fixture()
    vectors = np.zeros((20, 2048), dtype=np.float32)
    vectors[:, 0] = 1
    index = retrieval.build_index(vectors, pages)
    hits = retrieval.search(index, pages, vectors[:1])
    assert [item["page_number"] for item in hits] == [1, 2, 3, 4, 5]
    assert all(item["score"] == 1 for item in hits)
    assert retrieval.evaluate_hits(hits, [7])["hit_at_5"] is False


def cli_evaluate(raw: Path, labels: Path, destination: Path, cwd: Path):
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "notebooks"), str(ROOT / "services/ai/src")])
    env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    return subprocess.run([
        sys.executable, str(ROOT / "notebooks/colab_retrieval.py"),
        "--evaluate-report", str(raw), "--labels", str(labels), "--evaluation-output", str(destination),
    ], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)


def test_actual_cpu_cli_evaluation_preserves_raw_ranks_and_binds_portable_json_hash(tmp_path):
    raw = tmp_path / "retrieval.json"
    labels = tmp_path / "labels.json"
    raw_report = synthetic_report()
    raw_bytes = (json.dumps(raw_report, indent=2, allow_nan=False) + "\n").encode()
    raw.write_bytes(raw_bytes)
    labels.write_text(json.dumps({"ll": [7]}), encoding="utf-8")
    first_path = tmp_path / "evaluated-7.json"
    result = cli_evaluate(raw, labels, first_path, tmp_path)
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout)["evaluation_completed"] is True
    first = json.loads(first_path.read_text(encoding="utf-8"))
    assert first["retrieval_report_sha256"] == hashlib.sha256(raw_bytes).hexdigest()
    assert first["ground_truth_pdf_sha256"] == raw_report["pdf"]["sha256"]
    assert raw.read_bytes() == raw_bytes
    assert first["queries"][0]["evaluation"]["hit_at_1"] is False
    assert first["queries"][0]["evaluation"]["hit_at_5"] is True
    assert str(tmp_path) not in first_path.read_text(encoding="utf-8")
    labels.write_text(json.dumps({"ll": [12]}), encoding="utf-8")
    second_path = tmp_path / "evaluated-12.json"
    result = cli_evaluate(raw, labels, second_path, tmp_path)
    assert result.returncode == 0, result.stderr + result.stdout
    second = json.loads(second_path.read_text(encoding="utf-8"))
    assert second["queries"][0]["evaluation"]["hit_at_1"] is True
    assert [q["hits"] for q in first["queries"]] == [q["hits"] for q in second["queries"]]
    assert raw.read_bytes() == raw_bytes


def test_actual_cpu_cli_cannot_overwrite_raw_retrieval_evidence(tmp_path):
    raw = tmp_path / "retrieval.json"
    labels = tmp_path / "labels.json"
    raw.write_text(json.dumps(synthetic_report()), encoding="utf-8")
    original = raw.read_bytes()
    labels.write_text(json.dumps({"ll": [7]}), encoding="utf-8")
    result = cli_evaluate(raw, labels, raw, tmp_path)
    assert result.returncode == 1
    assert json.loads(result.stdout)["code"] == "raw_retrieval_report_must_be_preserved"
    assert raw.read_bytes() == original


@pytest.mark.parametrize("change", ["incomplete", "page_count", "page_mapping"])
def test_post_search_evaluation_requires_complete_canonical_page_coverage(change):
    report = synthetic_report()
    if change == "incomplete":
        report["completed"] = False
    elif change == "page_count":
        report["pdf"]["page_count"] = 19
    else:
        report["pages"][1]["page_number"] = 7
    with pytest.raises(retrieval.ProbeError):
        retrieval.evaluate_report(report, {"ll": [7]})
