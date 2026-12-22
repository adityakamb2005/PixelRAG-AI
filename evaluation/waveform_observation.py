"""Decode a transcribed development waveform using only its cited legend."""

from __future__ import annotations

import argparse
from pathlib import Path
from uuid import UUID

from document_corpus import EVIDENCE_LIMIT, MAX_QUESTIONS, ROOT, bounded, is_sha, parse_json, require, sha, write_json

LEVELS = ("high", "low", "zero", "unreadable")
FIELDS = {"citation_id", "boundaries_visible", "legend", "cells"}
MAX_CELLS = 64


def cell(value: object, *, visible_only: bool = False) -> tuple[str, str]:
    levels = LEVELS[:-1] if visible_only else LEVELS
    require(isinstance(value, list) and len(value) == 2 and all(item in levels for item in value),
            "invalid_waveform_levels")
    return value[0], value[1]


def decode(observation: dict, allowed_citations: set[str]) -> dict:
    """Use exact half-cell levels for context-free binary codes with visible legends."""
    require(isinstance(observation, dict) and set(observation) == FIELDS, "invalid_waveform_observation")
    citation = observation["citation_id"]
    require(isinstance(citation, str) and citation == str(UUID(citation))
            and citation in allowed_citations, "waveform_source_not_in_case")
    require(type(observation["boundaries_visible"]) is bool, "invalid_waveform_boundary")
    raw_cells = observation["cells"]
    require(isinstance(raw_cells, list) and len(raw_cells) <= MAX_CELLS, "invalid_waveform_cell_count")
    cells = [cell(item) for item in raw_cells]
    legend = observation["legend"]
    patterns = None
    if legend is not None:
        require(isinstance(legend, dict) and set(legend) == {"0", "1"}, "invalid_waveform_legend")
        zero, one = (cell(legend[bit], visible_only=True) for bit in ("0", "1"))
        require(zero != one, "ambiguous_waveform_legend")
        patterns = {zero: "0", one: "1"}
    if not observation["boundaries_visible"] or not cells:
        reason = "cell_boundaries_unverified"
    elif patterns is None:
        reason = "visible_legend_missing"
    elif any(item not in patterns for item in cells):
        reason = "trace_does_not_match_visible_legend"
    else:
        return {"status": "decoded", "bits": "".join(patterns[item] for item in cells), "citation_id": citation}
    return {"status": "insufficient_evidence", "reason": reason, "bits": None, "citation_id": None}


def record(case_id: str, candidate_bytes: bytes, reference_bytes: bytes, observation_bytes: bytes) -> dict:
    candidate = parse_json(candidate_bytes)
    references = parse_json(reference_bytes)["references"]
    require(candidate["mode"] == "candidate_4b" and candidate["completed"] is True
            and candidate["generation_executed"] is True and candidate["snapshot_checksums_verified"] is True
            and is_sha(candidate["rankings_sha256"]), "candidate_exports_required")
    cases = [row["id"] for row in candidate["answers"]]
    require(1 <= len(cases) <= MAX_QUESTIONS and len(set(cases)) == len(cases) and case_id in cases
            and all(references[case]["split"] == "development" for case in cases), "development_cases_required")
    case = next(row for row in candidate["answers"] if row["id"] == case_id)
    sources = case["sources"]
    require(1 <= len(sources) <= EVIDENCE_LIMIT and len({source["citation_id"] for source in sources}) == len(sources)
            and all(is_sha(source["sha256"]) for source in sources), "invalid_frozen_waveform_sources")
    result = decode(parse_json(observation_bytes), {source["citation_id"] for source in sources})
    return {"case_id": case_id, "rankings_sha256": candidate["rankings_sha256"],
            "candidate_sha256": sha(candidate_bytes), "reference_sha256": sha(reference_bytes),
            "observation_sha256": sha(observation_bytes), "result": result,
            "independent_visual_review_complete": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    for option in ("candidate", "references", "observation", "destination"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/evaluation").resolve())
                and destination.name.endswith(".private.json"), "private_destination_required")
        receipt = record(args.case, bounded(args.candidate, 2_000_000), bounded(args.references, 2_000_000),
                         bounded(args.observation, 32_000))
        write_json(destination, receipt)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        print("Private development waveform observation could not be verified.")
        return 1
    print("Private development waveform observation recorded for independent review.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
