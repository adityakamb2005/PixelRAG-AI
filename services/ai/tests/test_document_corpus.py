"""Offline corpus fixtures exercise boundaries without running inference."""

import copy
import importlib.util
from pathlib import Path

import pymupdf
import pytest


spec = importlib.util.spec_from_file_location(
    "document_corpus", Path(__file__).resolve().parents[3] / "evaluation/document_corpus.py",
)
corpus = importlib.util.module_from_spec(spec)
spec.loader.exec_module(corpus)


@pytest.fixture
def source(tmp_path):
    pdf = tmp_path / "fixture.pdf"
    with pymupdf.open() as doc:
        for index in range(6):
            doc.new_page(width=80, height=100).insert_text((12, 22), f"P{index + 1}")
        doc.save(pdf)
    return pdf


def test_part_boundaries_and_exact_original_page_order(source, tmp_path):
    target = tmp_path / "prepared"
    manifest = corpus.split_pdf(source, target, [4, 2])
    assert corpus.page_map(manifest) == {1: ("part-01", 1), 2: ("part-01", 2), 3: ("part-01", 3),
                                         4: ("part-01", 4), 5: ("part-02", 1), 6: ("part-02", 2)}
    for part in manifest["parts"]:
        path = target / part["filename"]
        assert corpus.sha(path.read_bytes()) == part["sha256"]
        with pymupdf.open(path) as doc:
            assert [page.get_text().strip() for page in doc] == [
                f"P{i}" for i in range(part["original_first"], part["original_last"] + 1)
            ]
    assert corpus.read_json(target / "corpus.json") == manifest


@pytest.mark.parametrize("sizes", [[101], [2, 3], [6, 0], [True, 5]])
def test_split_rejects_oversize_ranges_and_dropped_pages(source, tmp_path, sizes):
    with pytest.raises(ValueError, match="page_limit|coverage"):
        corpus.split_pdf(source, tmp_path / "bad", sizes)


@pytest.fixture
def evaluation(source, tmp_path):
    manifest = corpus.split_pdf(source, tmp_path / "prepared", [4, 2])
    mapping = corpus.page_map(manifest)
    questions = [{"id": "q001", "query": "Compare both synthetic views."},
                 {"id": "q002", "query": "What is imperceptible in the fixture?"}]
    rankings = {"completed": True, "corpus": manifest, "queries": []}
    for item in questions:
        pages = [1, 3, 4, 5, 2]
        hits = [{"rank": rank, "original_page": number, "part": mapping[number][0],
                 "local_page": mapping[number][1], "score": 0.7 - 0.1 * rank}
                for rank, number in enumerate(pages, 1)]
        rankings["queries"].append({**item, "hits": hits})
    refs = {"original_sha256": manifest["original_sha256"], "references": {
        "q001": {"split": "development", "category": "multi", "groups": [[1, 2], [5]], "criteria": ["synthetic"]},
        "q002": {"split": "held_out", "category": "unanswerable", "groups": [], "criteria": ["abstain"]},
    }}
    return rankings, manifest, questions, refs


def test_multi_page_support_and_unanswerable_denominators(evaluation):
    scored = corpus.score_retrieval(*evaluation)
    problem, unanswerable = scored["queries"]
    assert problem["hit_at_1"] and not problem["all_support_at_3"] and problem["all_support_at_5"]
    assert problem["support_recall_at_3"] == 0.5
    assert unanswerable["hit_at_1"] is None and unanswerable["all_support_at_5"] is None
    assert scored["summary"]["held_out"]["answerable"] == 0
    assert scored["summary"]["overall"]["unanswerable"] == 1
    assert corpus.oracle_selection(*evaluation) == {"q001": [1, 5]}


@pytest.mark.parametrize("case", ["gap", "wrong_local", "score", "tie", "labels_in_query", "out_of_range", "overlap"])
def test_scoring_rejects_shifted_maps_unsafe_inputs_and_reference_mixes(evaluation, case):
    report, manifest, questions, refs = copy.deepcopy(evaluation)
    hits = report["queries"][0]["hits"]
    if case == "gap":
        manifest["parts"][1]["original_first"] += 1
    elif case == "wrong_local":
        hits[3]["local_page"] = 5
    elif case == "score":
        hits[0]["score"] = float("nan")
    elif case == "tie":
        hits[4]["score"] = hits[3]["score"]
    elif case == "labels_in_query":
        questions[0]["expected_pages"] = [1]
    elif case == "out_of_range":
        refs["references"]["q001"]["groups"][0][0] = 7
    else:
        refs["references"]["q001"]["groups"].append([1])
    with pytest.raises(ValueError):
        corpus.score_retrieval(report, manifest, questions, refs)
