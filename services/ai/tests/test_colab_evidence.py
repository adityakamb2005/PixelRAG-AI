"""Private report integrity tests. Synthetic metadata is never GPU/semantic evidence."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from uuid import UUID, uuid5

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("colab_evidence_import", ROOT / "scripts/import-colab-results.py")
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)


def encoded(value):
    return (json.dumps(value, indent=2) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def synthetic_report():
    """Complete deterministic parser fixture; arbitrary scores deliberately make LL rank five."""
    memory = {"free_gib": 10.0, "total_gib": 14.56, "allocated_gib": 4.0,
              "reserved_gib": 4.5, "peak_allocated_gib": 4.2, "peak_reserved_gib": 4.6}
    stage = {"wall_seconds": 1.0, "memory_before": dict(memory), "memory_after": dict(memory)}
    pages = [{"row": n - 1, "page_number": n, "image": {
        "path": f"pages/page-{n}.png", "sha256": digest(f"synthetic PNG {n}".encode()),
        "width": 834, "height": 834}} for n in range(1, 21)]
    hits = [{"rank": rank, "row": n - 1, "page_number": n, "score": 1.0 - rank / 10,
             "image": copy.deepcopy(pages[n - 1]["image"])}
            for rank, n in enumerate([12, 3, 19, 1, 7], 1)]
    pin = evidence.model_pin()
    return {
        "schema_version": 1, "completed": True, "profile": evidence.LEGACY_PROFILE,
        "packages": {"transformers": "4.57.1", "numpy": "2.2.6", "faiss-cpu": "1.11.0", "pixelrag": "0.4.0"},
        "runtime": {"selected_dtype": "float16", "gpu": "Tesla T4"},
        "model_id": pin["model_id"], "model_revision": pin["revision"],
        "upstream_revision": evidence.UPSTREAM_REVISION, "snapshot_checksums_verified": True,
        "pdf": {"page_count": 20, "dpi": 200, "sha256": digest(b"%PDF-synthetic identity only")},
        "pages": pages, "page_vector_shape": [20, 2048],
        "index": {"type": "IndexFlatIP", "count": 20, "dimension": 2048,
                  "path": "index.faiss", "metric": "normalized-inner-product-cosine",
                  "sha256": digest(b"synthetic index bytes, not executable FAISS")},
        "embeddings": {"path": "embeddings.npz", "storage_dtype": "float32",
                       "sha256": digest(b"synthetic embedding bytes")},
        "timings": {"render_wall_seconds": 1.0, "page_embeddings_wall_seconds": 20.0,
                    "faiss_build_wall_seconds": 0.1, "index_persist_wall_seconds": 0.1,
                    "indexing_including_model_load_wall_seconds": 25.0,
                    "indexing_excluding_model_load_wall_seconds": 22.0,
                    "model_load": {**copy.deepcopy(stage), "wall_seconds": 3.0}},
        "per_page_embeddings": [{"page_number": n, **copy.deepcopy(stage)} for n in range(1, 21)],
        "gpu_memory_summary": {"peak_allocated_gib": 4.2, "peak_reserved_gib": 4.6,
                               "min_sampled_free_gib": 10.0},
        "queries": [{"id": query_id, "query": f"Synthetic {query_id} parser query", "hits": copy.deepcopy(hits),
                     "embedding": copy.deepcopy(stage), "search_wall_seconds": 0.01, "query_wall_seconds": 1.01}
                    for query_id in ("ll", "rr", "lr", "rl", "balance")],
        "labels_used_for_index_or_search": False, "semantic_metrics_evaluated": False,
        "vlm_answer_evaluated": False, "tile_retrieval_enabled": False,
    }


def reports(raw=None, labels=None):
    raw = synthetic_report() if raw is None else raw
    raw_bytes = encoded(raw)
    evaluation = evidence.evaluate_report(raw, {"ll": [7]} if labels is None else labels)
    evaluation.update(retrieval_report_sha256=digest(raw_bytes), ground_truth_pdf_sha256=raw["pdf"]["sha256"])
    return raw_bytes, encoded(evaluation)


def verified_fixture():
    return evidence.verify_reports(*reports())


def test_reviewed_profiles_preserve_history_and_require_new_identity():
    old = synthetic_report()
    assert evidence.verify_reports(*reports(old))["receipt"]["dependency_profile"]["basis"] == "inferred_from_archived_lock"
    current = copy.deepcopy(old)
    current["profile"] = evidence.PROFILE
    current["dependency_profile"] = evidence.dependency_identity()
    assert evidence.verify_reports(*reports(current))["receipt"]["dependency_profile"]["basis"] == "recorded_in_report"
    for field in ("id", "lock_sha256"):
        corrupt = copy.deepcopy(current)
        corrupt["dependency_profile"][field] = "unreviewed"
        with pytest.raises(evidence.EvidenceError):
            evidence.verify_reports(*reports(corrupt))
    old["dependency_profile"] = evidence.dependency_identity()
    with pytest.raises(evidence.EvidenceError, match="historical_dependency_profile_changed"):
        evidence.verify_reports(*reports(old))


def test_retrieval_package_versions_are_reviewed_not_just_hash_consistent():
    raw = synthetic_report()
    raw["packages"]["transformers"] = "unreviewed"
    with pytest.raises(evidence.EvidenceError, match="retrieval_packages_mismatch"):
        evidence.verify_reports(*reports(raw))


def test_valid_pair_preserves_raw_bytes_and_accepts_negative_ll_outcome():
    raw_bytes, eval_bytes = reports()
    verified = evidence.verify_reports(raw_bytes, eval_bytes)
    assert verified["receipt"]["reports_consistent"] is True
    assert verified["receipt"]["execution_provenance"] == "local report consistency checks only"
    assert verified["receipt"]["retrieval_sha256"] == digest(raw_bytes)
    assert verified["receipt"]["evaluation_sha256"] == digest(eval_bytes)
    assert verified["receipt"]["artifact_bytes_verified"] is False
    assert verified["receipt"]["vlm_or_application_citations_verified"] is False
    ll = verified["evaluation"]["queries"][0]["evaluation"]
    assert ll["hit_at_1"] is False and ll["hit_at_3"] is False and ll["hit_at_5"] is True
    assert ll["reciprocal_rank_at_5"] == 0.2
    assert verified["evaluation"]["evaluation_summary"]["pending_query_ids"] == ["rr", "lr", "rl", "balance"]


@pytest.mark.parametrize("case", ["raw_hash", "pdf_hash", "metric", "metadata", "hit", "query_order"])
def test_evaluation_tampering_fails(case):
    raw_bytes, eval_bytes = reports()
    evaluation = json.loads(eval_bytes)
    if case == "raw_hash":
        evaluation["retrieval_report_sha256"] = "0" * 64
    elif case == "pdf_hash":
        evaluation["ground_truth_pdf_sha256"] = "0" * 64
    elif case == "metric":
        evaluation["queries"][0]["evaluation"]["hit_at_1"] = True
    elif case == "metadata":
        evaluation["timings"]["render_wall_seconds"] = 99
    elif case == "hit":
        evaluation["queries"][0]["hits"][0]["score"] = 0.91
    else:
        evaluation["queries"].reverse()
    with pytest.raises(evidence.EvidenceError):
        evidence.verify_reports(raw_bytes, encoded(evaluation))


@pytest.mark.parametrize("case", ["model", "upstream", "dtype", "labels", "snapshot", "index", "shape",
                                  "page_coverage", "page_path", "ranking", "row_mapping", "score",
                                  "timing_total", "timing_page", "query_time", "gpu_memory", "schema_bool", "memory_shape"])
def test_corrupt_raw_report_is_rejected_even_with_matching_sha(case):
    raw = synthetic_report()
    if case == "model":
        raw["model_revision"] = "0" * 40
    elif case == "upstream":
        raw["upstream_revision"] = "0" * 40
    elif case == "dtype":
        raw["runtime"]["selected_dtype"] = "bfloat16"
    elif case == "labels":
        raw["labels_used_for_index_or_search"] = True
    elif case == "snapshot":
        raw["snapshot_checksums_verified"] = False
    elif case == "index":
        raw["index"]["count"] = 19
    elif case == "shape":
        raw["page_vector_shape"] = [20, 512]
    elif case == "page_coverage":
        raw["pages"][3]["page_number"] = 3
    elif case == "page_path":
        raw["pages"][0]["image"]["path"] = "../private.png"
    elif case == "ranking":
        raw["queries"][0]["hits"][0]["score"] = 0.1
    elif case == "row_mapping":
        raw["queries"][0]["hits"][0]["row"] = 6
    elif case == "score":
        raw["queries"][0]["hits"][0]["score"] = 1.01
    elif case == "timing_total":
        raw["timings"]["page_embeddings_wall_seconds"] = 0.1
    elif case == "timing_page":
        raw["per_page_embeddings"][1]["page_number"] = 1
    elif case == "query_time":
        raw["queries"][0]["query_wall_seconds"] = 999
    elif case == "schema_bool":
        raw["schema_version"] = True
    elif case == "memory_shape":
        raw["timings"]["model_load"]["memory_after"] = []
    else:
        raw["gpu_memory_summary"]["peak_allocated_gib"] = 0.1
    # Generate the evaluation from a valid fixture, mirror the corrupted raw metadata,
    # and bind its new SHA. Internal validation must still detect the inconsistency.
    evaluation = json.loads(reports()[1])
    for key, value in raw.items():
        if key != "queries":
            evaluation[key] = copy.deepcopy(value)
    for idx, q in enumerate(raw["queries"]):
        evaluation["queries"][idx].update(copy.deepcopy(q))
    evaluation["semantic_metrics_evaluated"] = True
    raw_bytes = encoded(raw)
    evaluation["retrieval_report_sha256"] = digest(raw_bytes)
    with pytest.raises(evidence.EvidenceError):
        evidence.verify_reports(raw_bytes, encoded(evaluation))


@pytest.mark.parametrize("data", [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b'[]', b'',
                                 b'{"a":' + b'1' * 5000 + b'}'])
def test_strict_json_rejects_duplicate_keys_nonfinite_and_wrong_shape(data):
    with pytest.raises(evidence.EvidenceError):
        evidence.parse(data)


def test_missing_artifacts_remain_explicitly_unverified():
    audit = evidence.audit_artifacts(verified_fixture())
    assert not any(audit[k] for k in ("pdf_verified", "index_verified", "images_verified", "embeddings_verified"))
    assert audit["faiss_replay_verified"] is False
    assert len(audit["missing"]) == 23
    assert "original_pdf" in audit["missing"] and "pages/page-20.png" in audit["missing"]


def test_existing_bad_artifact_fails_instead_of_becoming_missing(tmp_path):
    (tmp_path / "index.faiss").write_bytes(b"corrupt artifact")
    with pytest.raises(evidence.EvidenceError, match="artifact_checksum_mismatch"):
        evidence.audit_artifacts(verified_fixture(), artifacts_dir=tmp_path)


def test_matching_artifact_hashes_do_not_claim_faiss_replay_or_publication(tmp_path):
    verified = verified_fixture()
    pdf = tmp_path / "input.pdf"
    pdf.write_bytes(b"%PDF-synthetic identity only")
    (tmp_path / "index.faiss").write_bytes(b"synthetic index bytes, not executable FAISS")
    (tmp_path / "embeddings.npz").write_bytes(b"synthetic embedding bytes")
    (tmp_path / "pages").mkdir()
    for n in range(1, 21):
        (tmp_path / f"pages/page-{n}.png").write_bytes(f"synthetic PNG {n}".encode())
    audit = evidence.audit_artifacts(verified, artifacts_dir=tmp_path, pdf=pdf)
    assert all(audit[k] for k in ("pdf_verified", "index_verified", "images_verified", "embeddings_verified"))
    assert audit["missing"] == [] and audit["faiss_replay_verified"] is False
    assert evidence.ingestion_plan(verified, audit)["publishable"] is False


def test_mismatched_pdf_is_not_substituted(tmp_path):
    pdf = tmp_path / "different.pdf"
    pdf.write_bytes(b"%PDF-wrong source")
    with pytest.raises(evidence.EvidenceError, match="source_pdf_checksum_mismatch"):
        evidence.audit_artifacts(verified_fixture(), pdf=pdf)


def test_dry_run_mappings_use_contract_uuid5_identity_and_original_one_based_pages():
    owner = UUID("d33cf833-e3f4-45f8-9526-cbb47cc1d84a")
    document = UUID("397a2587-3874-48fe-a61f-1523f069eb1e")
    version = UUID("29064b18-d3d8-4a77-8280-453cbbf8255d")
    verified = verified_fixture()
    plan = evidence.ingestion_plan(verified, evidence.audit_artifacts(verified), str(owner), str(document), str(version))
    assert plan["publishable"] is False and plan["job_scope_verified"] is False
    build = evidence.BuildRequest.model_validate(plan["build_request"])
    assert build.owner_id == owner and build.index_version == version
    assert build.source.key == f"{owner}/{document}/original.pdf"
    assert len(plan["page_mappings"]) == 20
    for row, item in enumerate(plan["page_mappings"]):
        assert item["row"] == row and item["page_number"] == row + 1
        page = evidence.Page.model_validate({key: item[key] for key in evidence.Page.model_fields})
        assert page.id == uuid5(document, f"page:{row + 1}")
        assert page.image.key == f"{owner}/{document}/{page.id}.png"
    assert "pipeline_fingerprint" not in json.dumps(plan)


@pytest.mark.parametrize("ids", [("only-owner", None, None), ("invalid", "invalid", "invalid")])
def test_partial_or_invalid_scope_is_rejected(ids):
    verified = verified_fixture()
    with pytest.raises(evidence.EvidenceError):
        evidence.ingestion_plan(verified, evidence.audit_artifacts(verified), *ids)


def test_import_preserves_original_report_bytes_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    raw_bytes, eval_bytes = reports()
    raw, evaluation = tmp_path / "raw.json", tmp_path / "eval.json"
    raw.write_bytes(raw_bytes)
    evaluation.write_bytes(eval_bytes)
    destination = tmp_path / ".local/evaluation/colab"
    receipt = evidence.import_reports(raw, evaluation, destination)
    assert evidence.import_reports(raw, evaluation, destination) == receipt
    assert (destination / "retrieval.json").read_bytes() == raw_bytes
    assert (destination / "evaluation.json").read_bytes() == eval_bytes
    assert json.loads((destination / "verification.json").read_bytes())["reports_consistent"] is True
    assert json.loads((destination / "ingestion-plan.json").read_bytes())["publishable"] is False


def test_import_rejects_public_destination_and_conflicting_reports_without_overwrite(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    raw, evaluation = tmp_path / "raw.json", tmp_path / "eval.json"
    raw_bytes, eval_bytes = reports()
    raw.write_bytes(raw_bytes)
    evaluation.write_bytes(eval_bytes)
    with pytest.raises(evidence.EvidenceError, match="destination_must_be_private"):
        evidence.import_reports(raw, evaluation, tmp_path / "evaluation/public")
    assert not (tmp_path / "evaluation/public").exists()
    destination = tmp_path / ".local/evaluation/colab"
    destination.mkdir(parents=True)
    existing = destination / "evaluation.json"
    existing.write_bytes(b"existing private report")
    with pytest.raises(evidence.EvidenceError, match="refusing_to_overwrite"):
        evidence.import_reports(raw, evaluation, destination)
    assert existing.read_bytes() == b"existing private report"
    assert not (destination / "retrieval.json").exists()


@pytest.mark.parametrize("oversized_integer", [False, True])
def test_cli_rejects_invalid_reports_without_echoing_private_content(tmp_path, oversized_integer):
    raw = tmp_path / "raw.json"
    raw.write_text('{"fixture_content":"PRIVATE-SYNTHETIC-CONTENT"' +
                   (',"a":' + '1' * 5000 if oversized_integer else '') + '}', encoding="utf-8")
    result = subprocess.run([sys.executable, str(ROOT / "scripts/import-colab-results.py"),
        "--retrieval", str(raw), "--evaluation", str(raw)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 1
    assert json.loads(result.stdout) == {"verified": False, "code":
        "invalid_json" if oversized_integer else "invalid_report_structure_or_mapping"}
    assert "PRIVATE-SYNTHETIC-CONTENT" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
