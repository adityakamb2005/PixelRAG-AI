"""Bind independent fact-level review to a frozen private answer export."""

from __future__ import annotations

import argparse
from pathlib import Path

from document_corpus import ROOT, bounded, parse_json, require, score_retrieval, sha, write_json

FACT_VERDICTS = ("supported", "wrong", "omitted", "ambiguous")
VISUAL_VERDICTS = ("supported", "partial", "unsupported", "not_needed")


def template(answers_raw: bytes, reference_raw: bytes) -> dict:
    refs = parse_json(reference_raw)["references"]
    return {"answer_sha256": sha(answers_raw), "reference_sha256": sha(reference_raw), "reviewer_kind": None,
            "cases": {row["id"]: {"facts": [None] * len(refs[row["id"]]["criteria"]),
                                 "visual_grounding": None, "citations_supported": None, "unsupported_claims": None}
                      for row in parse_json(answers_raw)["answers"]}}


def summarize(answers_raw: bytes, reference_raw: bytes, review: dict, *, rankings_raw: bytes | None = None) -> dict:
    answers = parse_json(answers_raw)
    references = parse_json(reference_raw)
    refs = references["references"]
    require(isinstance(review, dict) and set(review) == {"answer_sha256", "reference_sha256", "reviewer_kind", "cases"}
            and review["answer_sha256"] == sha(answers_raw)
            and review["reference_sha256"] == sha(reference_raw)
            and review["reviewer_kind"] in ("assistant", "independent_human")
            and answers["completed"] is True
            and answers["mode"] in ("retrieved", "oracle", "contract_retry", "candidate_4b", "held_out_2b")
            and isinstance(review["cases"], dict), "review_provenance_mismatch")
    rows = answers["answers"]
    ids = [row["id"] for row in rows]
    require(len(ids) == len(set(ids)) and review["cases"].keys() == set(ids) and set(ids) <= set(refs),
            "review_case_coverage_mismatch")
    if answers["mode"] == "held_out_2b":
        require(bool(ids) and set(ids) == {case for case, ref in refs.items() if ref["split"] == "held_out"},
                "review_held_out_case_coverage_mismatch")
    retrieval = None
    if rankings_raw is not None:
        require(answers["mode"] == "retrieved" and answers.get("rankings_sha256") == sha(rankings_raw),
                "review_rankings_mismatch")
        ranking = parse_json(rankings_raw)
        questions = [{"id": row["id"], "query": row["query"]} for row in ranking["queries"]]
        require([row["id"] for row in questions] == ids, "review_rankings_case_coverage_mismatch")
        metrics = score_retrieval(ranking, ranking["corpus"], questions, references)
        retrieval = {row["id"]: row["all_support_at_3"] for row in metrics["queries"]}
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
        if passed:
            verdict = "passed" if answerable else "appropriately_abstained"
        elif (answerable and valid and status == "grounded" and grade["unsupported_claims"] == 0
              and "wrong" not in grade["facts"] and grade["visual_grounding"] in ("supported", "partial")):
            verdict = "incomplete"
        else:
            verdict = "failed"
        result = {"id": identifier, "split": ref["split"], "category": ref["category"],
                  "answerable": answerable, "contract_valid": valid, "factually_correct": bool(correct),
                  "passed": passed, "verdict": verdict, "unsupported_claims": grade["unsupported_claims"],
                  "visual_grounding": grade["visual_grounding"], "citations_supported": grade["citations_supported"],
                  "appropriate_abstention": passed if not answerable else None}
        if retrieval is not None:
            result["all_annotated_evidence_in_top_3"] = retrieval[identifier]
        results.append(result)
    summary = {}
    for split in ("overall", "development", "held_out"):
        group = [item for item in results if split == "overall" or item["split"] == split]
        unsupported = [item for item in group if not item["answerable"]]
        summary[split] = {"cases": len(group), "passed": sum(item["passed"] for item in group),
                          "factually_correct": sum(item["factually_correct"] for item in group),
                          "unsupported_claims": sum(item["unsupported_claims"] for item in group),
                          "abstention_expected": len(unsupported),
                          "correct_abstentions": sum(item["appropriate_abstention"] for item in unsupported),
                          "incomplete": sum(item["verdict"] == "incomplete" for item in group),
                          "failed": sum(item["verdict"] == "failed" for item in group)}
        if retrieval is not None:
            nonpassing = [item for item in group if item["answerable"] and not item["passed"]]
            summary[split]["nonpassing_with_complete_retrieval_evidence"] = sum(
                item["all_annotated_evidence_in_top_3"] is True for item in nonpassing)
            summary[split]["nonpassing_with_retrieval_gap"] = sum(
                item["all_annotated_evidence_in_top_3"] is False for item in nonpassing)
    return {"answer_sha256": sha(answers_raw), "reference_sha256": sha(reference_raw), "mode": answers["mode"],
            "reviewer_kind": review["reviewer_kind"], "reviewer_identity_authenticated": False,
            "automatic_semantic_validation": False, "summary": summary, "cases": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("answers", "references", "review", "destination"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--rankings", type=Path, help="Frozen retrieved rankings to separate evidence and generation failures")
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/evaluation").resolve()), "private_destination_required")
        output = summarize(bounded(args.answers, 2_000_000), bounded(args.references, 2_000_000),
                           parse_json(bounded(args.review, 2_000_000)),
                           rankings_raw=bounded(args.rankings, 2_000_000) if args.rankings else None)
        write_json(destination, output)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print("Private answer review could not be verified.")
        return 1
    print("Private answer review recorded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
