"""Bind independent fact-level review to a frozen private answer export."""

from __future__ import annotations

import argparse
from pathlib import Path

from document_corpus import ROOT, bounded, parse_json, require, sha, write_json

FACT_VERDICTS = ("supported", "wrong", "omitted", "ambiguous")
VISUAL_VERDICTS = ("supported", "partial", "unsupported", "not_needed")


def template(answers_raw: bytes, reference_raw: bytes) -> dict:
    refs = parse_json(reference_raw)["references"]
    return {"answer_sha256": sha(answers_raw), "reference_sha256": sha(reference_raw), "reviewer_kind": None,
            "cases": {row["id"]: {"facts": [None] * len(refs[row["id"]]["criteria"]),
                                 "visual_grounding": None, "citations_supported": None, "unsupported_claims": None}
                      for row in parse_json(answers_raw)["answers"]}}


def summarize(answers_raw: bytes, reference_raw: bytes, review: dict) -> dict:
    answers = parse_json(answers_raw)
    refs = parse_json(reference_raw)["references"]
    require(isinstance(review, dict) and set(review) == {"answer_sha256", "reference_sha256", "reviewer_kind", "cases"}
            and review["answer_sha256"] == sha(answers_raw)
            and review["reference_sha256"] == sha(reference_raw)
            and review["reviewer_kind"] in ("assistant", "independent_human")
            and answers["completed"] is True and answers["mode"] in ("retrieved", "oracle")
            and isinstance(review["cases"], dict), "review_provenance_mismatch")
    rows = answers["answers"]
    ids = [row["id"] for row in rows]
    require(len(ids) == len(set(ids)) and review["cases"].keys() == set(ids) and set(ids) <= set(refs),
            "review_case_coverage_mismatch")
    results = []
    for row in rows:
        identifier = row["id"]
        ref, grade = refs[identifier], review["cases"][identifier]
        require(isinstance(grade, dict)
                and set(grade) == {"facts", "visual_grounding", "citations_supported", "unsupported_claims"}
                and isinstance(grade["facts"], list) and len(grade["facts"]) == len(ref["criteria"])
                and all(verdict in FACT_VERDICTS for verdict in grade["facts"])
                and grade["visual_grounding"] in VISUAL_VERDICTS
                and type(grade["citations_supported"]) is bool
                and type(grade["unsupported_claims"]) is int and 0 <= grade["unsupported_claims"] <= 100
                and type(row["output_contract_valid"]) is bool, "invalid_review_criteria")
        valid = row["output_contract_valid"]
        answerable = bool(ref["groups"])
        status = row.get("answer", {}).get("answer_status")
        correct = valid and all(fact == "supported" for fact in grade["facts"]) and grade["unsupported_claims"] == 0
        if answerable:
            passed = bool(correct and status == "grounded" and grade["citations_supported"]
                          and grade["visual_grounding"] == "supported")
        else:
            passed = bool(correct and status == "insufficient_evidence" and grade["visual_grounding"] == "not_needed")
        results.append({"id": identifier, "split": ref["split"], "category": ref["category"],
                        "answerable": answerable, "contract_valid": valid, "factually_correct": bool(correct),
                        "passed": passed, "unsupported_claims": grade["unsupported_claims"],
                        "appropriate_abstention": passed if not answerable else None})
    summary = {}
    for split in ("overall", "development", "held_out"):
        group = [item for item in results if split == "overall" or item["split"] == split]
        unsupported = [item for item in group if not item["answerable"]]
        summary[split] = {"cases": len(group), "passed": sum(item["passed"] for item in group),
                          "factually_correct": sum(item["factually_correct"] for item in group),
                          "unsupported_claims": sum(item["unsupported_claims"] for item in group),
                          "abstention_expected": len(unsupported),
                          "correct_abstentions": sum(item["appropriate_abstention"] for item in unsupported)}
    return {"answer_sha256": sha(answers_raw), "reference_sha256": sha(reference_raw), "mode": answers["mode"],
            "reviewer_kind": review["reviewer_kind"], "reviewer_identity_authenticated": False,
            "automatic_semantic_validation": False, "summary": summary, "cases": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("answers", "references", "review", "destination"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/evaluation").resolve()), "private_destination_required")
        output = summarize(bounded(args.answers, 2_000_000), bounded(args.references, 2_000_000),
                           parse_json(bounded(args.review, 2_000_000)))
        write_json(destination, output)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print("Private answer review could not be verified.")
        return 1
    print("Private answer review recorded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
