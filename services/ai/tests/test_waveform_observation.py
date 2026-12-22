"""CPU fixtures for deterministic trace decoding and development case isolation."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "evaluation"))

from document_corpus import sha
from waveform_observation import decode, record

SOURCE = "a12e7f5d-2607-4ee2-b16a-dc42c5900efd"
OTHER = "ab223891-83f7-44e5-8ef4-5393b0bb168c"


@pytest.fixture
def observed():
    return {"citation_id": SOURCE, "boundaries_visible": True,
            "legend": {"0": ["low", "low"], "1": ["high", "high"]},
            "cells": [["high", "high"], ["low", "low"], ["high", "high"]]}


def test_legend_orientation_is_used_verbatim(observed):
    assert decode(observed, {SOURCE}) == {"status": "decoded", "bits": "101", "citation_id": SOURCE}
    observed["legend"]["0"], observed["legend"]["1"] = observed["legend"]["1"], observed["legend"]["0"]
    assert decode(observed, {SOURCE})["bits"] == "010"
    observed["legend"] = {"0": ["high", "low"], "1": ["low", "high"]}
    observed["cells"] = [["low", "high"], ["high", "low"]]
    assert decode(observed, {SOURCE})["bits"] == "10"


@pytest.mark.parametrize(("missing", "reason"), [
    ({"boundaries_visible": False}, "cell_boundaries_unverified"),
    ({"cells": []}, "cell_boundaries_unverified"),
    ({"legend": None}, "visible_legend_missing"),
    ({"cells": [["unreadable", "high"]]}, "trace_does_not_match_visible_legend"),
    ({"cells": [["high", "low"]]}, "trace_does_not_match_visible_legend"),
])
def test_never_fills_missing_or_conflicting_evidence(observed, missing, reason):
    assert decode(observed | missing, {SOURCE}) == {"status": "insufficient_evidence", "reason": reason,
                                                    "bits": None, "citation_id": None}


@pytest.mark.parametrize("invalid", [
    {"citation_id": OTHER}, {"boundaries_visible": 1}, {"cells": [["high"]]},
    {"cells": [["high", "high"]] * 65}, {"legend": {"0": ["high", "high"], "1": ["high", "high"]}},
    {"legend": {"0": ["high", "unreadable"], "1": ["low", "low"]}},
    {"expected_bits": "101"},
])
def test_invalid_or_foreign_observations_are_rejected(observed, invalid):
    with pytest.raises(ValueError):
        decode(observed | invalid, {SOURCE})


def test_record_binds_exact_bytes_and_rejects_mixed_holdout_exports(observed):
    candidate = {"mode": "candidate_4b", "completed": True, "generation_executed": True,
                 "snapshot_checksums_verified": True, "rankings_sha256": "1" * 64, "answers": [
                     {"id": "q001", "sources": [{"citation_id": SOURCE, "sha256": "b" * 64}]},
                 ]}
    references = {"references": {"q001": {"split": "development"}, "q002": {"split": "held_out"}}}
    payload = json.dumps(observed).encode()
    frozen = json.dumps(candidate).encode()
    refs = json.dumps(references).encode()
    receipt = record("q001", frozen, refs, payload)
    assert receipt["candidate_sha256"] == sha(frozen) and receipt["observation_sha256"] == sha(payload)
    assert receipt["reference_sha256"] == sha(refs) and receipt["rankings_sha256"] == "1" * 64
    assert receipt["independent_visual_review_complete"] is False
    candidate["answers"].append({"id": "q002"})
    with pytest.raises(ValueError, match="development_cases_required"):
        record("q001", json.dumps(candidate).encode(), refs, payload)
