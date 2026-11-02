"""Verify private Colab evidence; never publish indexes or mutate application state."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from uuid import UUID, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/ai/src"))
sys.path.insert(0, str(ROOT / "notebooks"))
from colab_retrieval import LEGACY_PROFILE, PROFILE, evaluate_report, validate_pages, validate_queries
from colab_t4 import (DEPENDENCY_PROFILE, LEGACY_DEPENDENCY_PROFILE, ProbeError,
                      dependency_identity, dependency_versions)
from pixelrag_ai.config import UPSTREAM_REVISION
from pixelrag_ai.model_snapshot import model_pin
from pixelrag_ai.models import BuildRequest, Page


class EvidenceError(ValueError):
    """Safe error code without document content or credentials."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise EvidenceError(code)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def parse(data: bytes) -> dict:
    require(0 < len(data) <= 5_000_000, "report_size_invalid")
    def invalid_constant(value: str) -> None:
        raise EvidenceError("nonfinite_json_number")
    try:
        result = json.loads(data, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    except EvidenceError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise EvidenceError("invalid_json") from None
    require(isinstance(result, dict), "report_object_required")
    return result


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def hash_value(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)


def verify_reports(raw_bytes: bytes, eval_bytes: bytes, expected_pages: int = 20) -> dict:
    """Recompute metrics without changing hits; hashes prove consistency, not provenance."""
    raw, evaluation = parse(raw_bytes), parse(eval_bytes)
    try:
        require(type(raw["schema_version"]) is int and raw["schema_version"] == 1
                and raw["completed"] is True, "incomplete_report")
        pin = model_pin()
        require(raw["model_id"] == pin["model_id"] and raw["model_revision"] == pin["revision"]
                and raw["upstream_revision"] == UPSTREAM_REVISION, "model_pin_mismatch")
        require(raw["profile"] in (LEGACY_PROFILE, PROFILE) and raw["runtime"]["selected_dtype"] == "float16",
                "experiment_profile_mismatch")
        legacy = raw["profile"] == LEGACY_PROFILE
        dependencies = dependency_identity(LEGACY_DEPENDENCY_PROFILE if legacy else DEPENDENCY_PROFILE)
        if legacy:
            require("dependency_profile" not in raw, "historical_dependency_profile_changed")
        else:
            require(canonical(raw["dependency_profile"]) == canonical(dependencies), "retrieval_dependency_profile_mismatch")
        versions = dependency_versions(dependencies["id"])
        require(raw["packages"] == {**{name: versions[name] for name in ("transformers", "numpy", "faiss-cpu")},
                                    "pixelrag": "0.4.0"}, "retrieval_packages_mismatch")
        dependencies = {**dependencies, "basis": "inferred_from_archived_lock" if legacy else "recorded_in_report"}
        require(raw["snapshot_checksums_verified"] is True, "snapshot_not_verified")
        for flag in ("labels_used_for_index_or_search", "semantic_metrics_evaluated",
                     "vlm_answer_evaluated", "tile_retrieval_enabled"):
            require(raw[flag] is False, "unexpected_evidence_scope")
        validate_pages(raw["pages"])
        require(len(raw["pages"]) == raw["pdf"]["page_count"] == expected_pages
                and raw["pdf"]["dpi"] == 200 and hash_value(raw["pdf"]["sha256"]), "pdf_metadata_mismatch")
        require(raw["page_vector_shape"] == [expected_pages, 2048], "embedding_shape_mismatch")
        index = raw["index"]
        require(index["type"] == "IndexFlatIP" and index["count"] == expected_pages
                and index["dimension"] == 2048 and index["path"] == "index.faiss"
                and index["metric"] == "normalized-inner-product-cosine"
                and hash_value(index["sha256"]), "index_metadata_mismatch")
        require(raw["embeddings"]["path"] == "embeddings.npz"
                and raw["embeddings"]["storage_dtype"] == "float32"
                and hash_value(raw["embeddings"]["sha256"]), "embeddings_metadata_mismatch")
        queries = raw["queries"]
        validate_queries([{"id": q["id"], "query": q["query"]} for q in queries])
        require(all(type(h["score"]) in (int, float) and -1 <= h["score"] <= 1
                    and type(h["rank"]) is int and type(h["page_number"]) is int
                    for q in queries for h in q["hits"]), "invalid_similarity_or_rank")
        require(evaluation["retrieval_report_sha256"] == sha(raw_bytes), "raw_report_hash_mismatch")
        require(evaluation["ground_truth_pdf_sha256"] == raw["pdf"]["sha256"], "pdf_hash_mismatch")
        labels = {q["id"]: q["evaluation"]["relevant_pages"] for q in evaluation["queries"]}
        recomputed = evaluate_report(raw, labels)
        recomputed.update(retrieval_report_sha256=sha(raw_bytes), ground_truth_pdf_sha256=raw["pdf"]["sha256"])
        require(canonical(recomputed) == canonical(evaluation), "evaluation_or_raw_metadata_changed")
        timings = raw["timings"]
        timing_keys = ("render_wall_seconds", "page_embeddings_wall_seconds", "faiss_build_wall_seconds",
                       "index_persist_wall_seconds", "indexing_including_model_load_wall_seconds",
                       "indexing_excluding_model_load_wall_seconds")
        require(all(number(timings[k]) for k in timing_keys), "invalid_timings")
        page_stats = raw["per_page_embeddings"]
        require([p["page_number"] for p in page_stats] == list(range(1, expected_pages + 1)), "timing_page_coverage")
        stages = [timings["model_load"], *page_stats, *(q["embedding"] for q in queries)]
        require(all(number(s["wall_seconds"]) for s in stages), "invalid_stage_timings")
        require(close(sum(p["wall_seconds"] for p in page_stats), timings["page_embeddings_wall_seconds"])
                and close(timings["model_load"]["wall_seconds"] + timings["indexing_excluding_model_load_wall_seconds"],
                          timings["indexing_including_model_load_wall_seconds"]), "timing_totals_mismatch")
        require(timings["indexing_excluding_model_load_wall_seconds"] + 1e-6 >=
                sum(timings[k] for k in timing_keys[:4]), "indexing_time_incomplete")
        for q in queries:
            require(number(q["search_wall_seconds"]) and number(q["query_wall_seconds"])
                    and close(q["embedding"]["wall_seconds"] + q["search_wall_seconds"], q["query_wall_seconds"]),
                    "query_timing_mismatch")
        for stage in stages:
            for point in ("memory_before", "memory_after"):
                require(all(number(v) for v in stage[point].values()), "invalid_gpu_memory")
        memory = raw["gpu_memory_summary"]
        for key in ("peak_allocated_gib", "peak_reserved_gib"):
            require(number(memory[key]) and close(memory[key], max(s["memory_after"][key] for s in stages)),
                    "gpu_summary_mismatch")
        require(close(memory["min_sampled_free_gib"], min(s[p]["free_gib"] for s in stages
                                                       for p in ("memory_before", "memory_after"))), "gpu_summary_mismatch")
    except EvidenceError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError, ProbeError):
        raise EvidenceError("invalid_report_structure_or_mapping") from None
    summary = {"pages": expected_pages, "dimension": 2048, "model_revision": raw["model_revision"],
               "timings": {k: timings[k] for k in timing_keys}, "gpu_memory": memory,
               "evaluation": evaluation["evaluation_summary"],
               "rankings": [{"id": q["id"], "hits": [{k: h[k] for k in ("rank", "page_number", "score")}
                                                        for h in q["hits"]],
                             "query_wall_seconds": q["query_wall_seconds"]} for q in queries]}
    return {"retrieval": raw, "evaluation": evaluation, "receipt": {
        "reports_consistent": True, "retrieval_sha256": sha(raw_bytes), "evaluation_sha256": sha(eval_bytes),
        "dependency_profile": dependencies,
        "execution_provenance": "user-confirmed Colab execution; local report consistency checks",
        "artifact_bytes_verified": False, "vlm_or_application_citations_verified": False, "summary": summary}}


def read_bounded(path: Path, limit: int) -> bytes:
    require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= limit, "invalid_input_file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "input_file_too_large")
    return data


def audit_artifacts(verified: dict, artifacts_dir: Path | None = None, pdf: Path | None = None) -> dict:
    """Optional byte integrity only. Does not deserialize an externally supplied FAISS index."""
    raw = verified["retrieval"]
    result = {"pdf_verified": False, "index_verified": False, "images_verified": False,
              "embeddings_verified": False, "missing": [], "faiss_replay_verified": False}
    if pdf is not None:
        data = read_bounded(pdf, 52_428_800)
        require(data.startswith(b"%PDF-") and sha(data) == raw["pdf"]["sha256"], "source_pdf_checksum_mismatch")
        result["pdf_verified"] = True
    else:
        result["missing"].append("original_pdf")
    files = [(raw["index"], "index_verified", 10_000_000),
             (raw["embeddings"], "embeddings_verified", 20_971_520)]
    files.extend((p["image"], "image", 20_971_520) for p in raw["pages"])
    images = 0
    for metadata, flag, limit in files:
        relative = metadata["path"]  # Validated canonical filenames, never arbitrary report paths.
        if artifacts_dir is None or not (artifacts_dir / relative).exists():
            result["missing"].append(relative)
            continue
        path = artifacts_dir / relative
        base = artifacts_dir.resolve()
        require(path.resolve().is_relative_to(base) and not any(p.is_symlink() for p in
                [artifacts_dir, path.parent, path]), "unsafe_artifact_path")
        data = read_bounded(path, limit)
        require(sha(data) == metadata["sha256"], "artifact_checksum_mismatch")
        if flag == "image":
            images += 1
        else:
            result[flag] = True
    result["images_verified"] = images == len(raw["pages"])
    return result


def ingestion_plan(verified: dict, audit: dict, owner_id: str | None = None,
                   document_id: str | None = None, index_version: str | None = None) -> dict:
    """Contract-valid prospective mappings only; no fingerprint, publication, SQL or network writes."""
    result = {"publishable": False, "job_scope_verified": False, "page_mappings": [], "build_request": None,
              "blockers": ["Colab FP16/Python 3.13 artifacts are not validated production BF16/Python 3.12 indexes",
                           "Real owned upload, durable job, current lease and fenced publication are required",
                           "Live query embedding requires a compatible private GPU service; cached queries are not inference"]}
    if audit["missing"]:
        result["blockers"].append("Source PDF and/or complete artifact bytes unavailable for verification")
    supplied = (owner_id, document_id, index_version)
    require(all(supplied) or not any(supplied), "all_scope_ids_required")
    if all(supplied):
        try:
            owner, document, version = (UUID(v) for v in supplied)
            result["build_request"] = BuildRequest(owner_id=owner, document_id=document, index_version=version,
                source={"bucket": "documents", "key": f"{owner}/{document}/original.pdf"},
                sha256=verified["retrieval"]["pdf"]["sha256"]).model_dump(mode="json")
            for p in verified["retrieval"]["pages"]:
                page_id = uuid5(document, f"page:{p['page_number']}")
                page = Page(id=page_id, document_id=document, page_number=p["page_number"],
                    width=p["image"]["width"], height=p["image"]["height"],
                    image={"bucket": "page-images", "key": f"{owner}/{document}/{page_id}.png"})
                result["page_mappings"].append({"row": p["row"], **page.model_dump(mode="json"),
                                                "image_sha256": p["image"]["sha256"]})
        except (ValueError, TypeError, AttributeError):
            raise EvidenceError("invalid_scope_ids") from None
    return result


def import_reports(retrieval: Path, evaluation: Path, destination: Path, artifacts: Path | None = None,
                   pdf: Path | None = None) -> dict:
    private_root = ROOT / ".local/evaluation"
    require(destination.resolve().is_relative_to(private_root.resolve()), "destination_must_be_private_local_evaluation")
    raw_bytes, eval_bytes = read_bounded(retrieval, 5_000_000), read_bounded(evaluation, 5_000_000)
    verified = verify_reports(raw_bytes, eval_bytes)
    audit = audit_artifacts(verified, artifacts, pdf)
    receipt = {**verified["receipt"], "artifact_audit": audit,
               "artifact_bytes_verified": all(audit[k] for k in
                   ("pdf_verified", "index_verified", "images_verified", "embeddings_verified"))}
    plan = ingestion_plan(verified, audit)
    payloads = {"retrieval.json": raw_bytes, "evaluation.json": eval_bytes,
                "verification.json": (json.dumps(receipt, indent=2, allow_nan=False) + "\n").encode(),
                "ingestion-plan.json": (json.dumps(plan, indent=2, allow_nan=False) + "\n").encode()}
    # Check every collision before creating anything. Preserve original report bytes and hashes.
    for name in ("retrieval.json", "evaluation.json"):
        path = destination / name
        require(not path.exists() or read_bounded(path, 5_000_000) == payloads[name], "refusing_to_overwrite_different_report")
    destination.mkdir(parents=True, exist_ok=True)
    for name, data in payloads.items():
        path = destination / name
        require(not path.is_symlink(), "unsafe_destination")
        if name in ("retrieval.json", "evaluation.json") and path.exists():
            continue
        with path.open("xb" if name in ("retrieval.json", "evaluation.json") else "wb") as stream:
            stream.write(data)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retrieval", type=Path, required=True)
    parser.add_argument("--evaluation", type=Path, required=True)
    parser.add_argument("--destination", type=Path, default=ROOT / ".local/evaluation/colab")
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--pdf", type=Path)
    args = parser.parse_args()
    try:
        receipt = import_reports(args.retrieval, args.evaluation, args.destination, args.artifacts, args.pdf)
    except (EvidenceError, OSError) as exc:
        print(json.dumps({"verified": False, "code": str(exc) if isinstance(exc, EvidenceError) else "file_io_failed"}))
        raise SystemExit(1) from None
    print(json.dumps({"verified": True, "summary": receipt["summary"], "artifact_audit": receipt["artifact_audit"]}, indent=2))


if __name__ == "__main__":
    main()
