"""Reviewer-record mechanics with synthetic claims; no automatic image truth labels."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("grounding_review", Path(__file__).resolve().parents[3] / "evaluation/grounding_review.py")
reviewer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reviewer)


def records():
    generation = {"source": {"pdf_sha256": "a" * 64, "image": {"sha256": "b" * 64}},
                  "answer": {"answer_status": "grounded"}, "output_contract_valid": True}
    review = {"schema_version": 1, "generation_report_sha256": "c" * 64,
              "pdf_sha256": "a" * 64, "source_image_sha256": "b" * 64,
              "reviewer": {"kind": "assistant"}, "criteria": {
                  key: {"verdict": "supported", "observation": "Synthetic reviewer observation, not private image evidence."}
                  for key in reviewer.DIMENSIONS}}
    return generation, review


@pytest.mark.parametrize("dimension,observation", [
    ("node_relationships", "Reviewer says the described parent-child relationship contradicts the inspected fixture."),
    ("operation_direction", "Reviewer says the named operation direction contradicts the inspected fixture."),
    ("claim_support", "Reviewer says a claimed extra subtree has no supporting visible evidence."),
    ("figure_selection", "Reviewer says the answer conflates two separate figures."),
])
def test_explicit_reviewer_failure_overrides_model_grounded_claim(dimension, observation):
    generation, review = records()
    review["criteria"][dimension] = {"verdict": "contradicted", "observation": observation}
    result = reviewer.summarize_review(review, generation, "c" * 64)
    assert result["outcome"] == "failed" and result["output_contract_valid"] is True
    assert result["model_answer_status"] == "grounded"
    assert result["semantic_correctness_automatically_verified"] is False
    assert result["independent_human_review"] == "pending"


@pytest.mark.parametrize("verdict", ["unreadable", "not_assessed"])
def test_missing_or_ambiguous_evidence_does_not_pass(verdict):
    generation, review = records()
    review["criteria"]["evidence_sufficiency"]["verdict"] = verdict
    assert reviewer.summarize_review(review, generation, "c" * 64)["outcome"] == "incomplete"


def test_assistant_review_cannot_establish_independent_human_accuracy():
    generation, review = records()
    result = reviewer.summarize_review(review, generation, "c" * 64)
    assert result["outcome"] == "provisional_pass" and result["independent_human_review"] == "pending"
    review["reviewer"]["kind"] = "independent_human"
    result = reviewer.summarize_review(review, generation, "c" * 64)
    assert result["outcome"] == "reviewer_asserted_pass"
    assert result["reviewer_identity_authenticated"] is False
    assert result["semantic_correctness_automatically_verified"] is False


@pytest.mark.parametrize("case", ["report", "pdf", "image", "missing_criterion", "missing_observation", "claimed_boolean"])
def test_review_records_require_bound_evidence_and_explicit_observations(case):
    generation, review = records()
    if case == "report": review["generation_report_sha256"] = "d" * 64
    elif case == "pdf": review["pdf_sha256"] = "d" * 64
    elif case == "image": review["source_image_sha256"] = "d" * 64
    elif case == "missing_criterion": del review["criteria"]["node_relationships"]
    elif case == "missing_observation": review["criteria"]["node_relationships"]["observation"] = " "
    elif case == "claimed_boolean": review["criteria"]["node_relationships"]["verdict"] = True
    with pytest.raises(ValueError):
        reviewer.summarize_review(review, generation, "c" * 64)
