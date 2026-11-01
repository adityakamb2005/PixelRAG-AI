"""Validate reviewer annotations, never infer diagram truth from generated prose.

The reviewer must inspect the authorized original image. This module checks record
integrity and combines explicitly supplied verdicts; it has no vision model, answer
key, keyword-based grader or claim to authenticate the reviewer's identity.
"""
from __future__ import annotations

import re

DIMENSIONS = ("figure_selection", "node_relationships", "operation_direction", "claim_support", "evidence_sufficiency")
VERDICTS = {"supported", "contradicted", "unreadable", "not_assessed", "not_applicable"}


def summarize_review(review: dict, generation: dict, report_sha256: str) -> dict:
    """Return safe provenance/status only; private observations stay in the review."""
    source = generation["source"]
    expected = {"generation_report_sha256": report_sha256,
                "pdf_sha256": source["pdf_sha256"], "source_image_sha256": source["image"]["sha256"]}
    if type(review.get("schema_version")) is not int or review["schema_version"] != 1:
        raise ValueError("invalid_review_schema")
    if any(not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{64}", value) is None
           or review.get(key) != value for key, value in expected.items()):
        raise ValueError("review_evidence_mismatch")
    reviewer = review.get("reviewer")
    if (not isinstance(reviewer, dict) or not isinstance(reviewer.get("kind"), str)
            or reviewer["kind"] not in {"assistant", "independent_human"}):
        raise ValueError("reviewer_kind_required")
    criteria = review.get("criteria")
    if not isinstance(criteria, dict) or set(criteria) != set(DIMENSIONS):
        raise ValueError("incomplete_review_criteria")
    verdicts = []
    for key in DIMENSIONS:
        criterion = criteria[key]
        if (not isinstance(criterion, dict) or not isinstance(criterion.get("verdict"), str)
                or criterion["verdict"] not in VERDICTS
                or not isinstance(criterion.get("observation"), str)
                or not 1 <= len(criterion["observation"].strip()) <= 4000):
            raise ValueError("review_observation_required")
        verdicts.append(criterion["verdict"])
    if "contradicted" in verdicts:
        outcome = "failed"
    elif any(value in {"unreadable", "not_assessed"} for value in verdicts) or "supported" not in verdicts:
        outcome = "incomplete"
    else:
        outcome = "reviewer_asserted_pass" if reviewer["kind"] == "independent_human" else "provisional_pass"
    return {
        **expected, "reviewer_kind": reviewer["kind"], "reviewer_identity_authenticated": False,
        "outcome": outcome, "criteria_verdicts": dict(zip(DIMENSIONS, verdicts, strict=True)),
        "model_answer_status": generation.get("answer", {}).get("answer_status"),
        "output_contract_valid": generation.get("output_contract_valid") is True,
        "semantic_correctness_automatically_verified": False,
        "independent_human_review": "pending" if reviewer["kind"] == "assistant" else "recorded_reviewer_assertion",
        "production_pipeline_verified": False,
    }
