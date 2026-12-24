"""Recheck Colab visual corpus evidence and score it against private references."""

from __future__ import annotations

import argparse
import io
import math
from pathlib import Path
import re
import stat
from statistics import median
import sys
from tempfile import TemporaryDirectory
import time
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZipFile

import faiss
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in ("evaluation", "notebooks", "services/ai/src")]
from document_corpus import (
    EVIDENCE_LIMIT, bounded, oracle_selection, page_map, parse_json, read_json, require, score_retrieval, sha,
    validate_questions, validate_references, validated_rankings, write_json,
)
from document_answer_review import template as review_template
from colab_document_eval import (
    CANDIDATE_MODE, CONTRACT_RETRY_PROMPT, HELD_OUT_BASELINE_MODE, PROMPT, PROFILE, PartIndex,
    candidate_pin, merge_question, validate_answer,
)
from colab_retrieval import validate_pages
from colab_t4 import (CANDIDATE_DEPENDENCY_PROFILE, REQUALIFIED_DEPENDENCY_PROFILE, dependency_identity,
                     dependency_versions)
from colab_vlm import MAX_PIXELS, MAX_NEW_TOKENS, pin
from pixelrag_ai.config import UPSTREAM_REVISION
from pixelrag_ai.model_snapshot import model_pin

ARCHIVE_LIMIT = 40 * 1024**2


def nonnegative(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def duration(value: float) -> float:
    require(nonnegative(value), "invalid_wall_time")
    return value


def latencies(values: list[float]) -> dict:
    wall = sorted(duration(value) for value in values)
    return {"observations": len(wall), "wall_seconds_total": math.fsum(wall), "wall_seconds_median": median(wall),
            "wall_seconds_p95_nearest_rank": wall[math.ceil(0.95 * len(wall)) - 1]}


def measurements(records: list[dict]) -> dict:
    times = latencies([record["wall_seconds"] for record in records])
    peak_allocated = peak_reserved = 0.0
    for record in records:
        for state in (record["memory_before"], record["memory_after"]):
            total, free = state["total_gib"], state["free_gib"]
            allocated, reserved = state["allocated_gib"], state["reserved_gib"]
            peak_current, peak_cached = state["peak_allocated_gib"], state["peak_reserved_gib"]
            require(all(nonnegative(value) for value in (total, free, allocated, reserved, peak_current, peak_cached))
                    and 0 < total and free <= total and allocated <= reserved <= peak_cached <= total
                    and allocated <= peak_current <= peak_cached, "invalid_gpu_memory_measurement")
            peak_allocated = max(peak_allocated, peak_current)
            peak_reserved = max(peak_reserved, peak_cached)
    return {**times, "peak_allocated_gib": peak_allocated, "peak_reserved_gib": peak_reserved}


def retrieval_measurements(report: dict) -> dict:
    return {
        "model_load": measurements([report["model_load"]]),
        "part_rendering": latencies([part["render_wall_seconds"] for part in report["parts"]]),
        "page_embeddings": measurements([item for part in report["parts"] for item in part["image_embeddings"]]),
        "query_embeddings": measurements([query["query_embedding"] for query in report["queries"]]),
        "faiss_search": latencies([query["faiss_wall_seconds"] for query in report["queries"]]),
    }


def read_archive(data: bytes, allowed: set[str]) -> dict[str, bytes]:
    require(0 < len(data) <= ARCHIVE_LIMIT, "result_archive_size_limit")
    with ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        require(1 <= len(members) <= len(allowed) and sum(item.file_size for item in members) <= ARCHIVE_LIMIT,
                "result_archive_expanded_limit")
        seen = {}
        for item in members:
            name = item.filename
            require(item.orig_filename == name and name in allowed and name not in seen and not item.is_dir()
                    and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                    and 0 < item.file_size <= 2_000_000, "unsafe_result_archive_member")
            seen[name] = archive.read(item)
        return seen


def checked_matrix(data: bytes, rows: int) -> np.ndarray:
    stream = io.BytesIO(data)
    require(np.lib.format.read_magic(stream) == (1, 0), "unknown_vector_format")
    shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream, max_header_size=256)
    require(shape == (rows, 2048) and not fortran and dtype == np.dtype("<f4")
            and len(data) - stream.tell() == rows * 2048 * 4, "vector_shape_or_dtype_changed")
    matrix = np.frombuffer(data, dtype="<f4", offset=stream.tell()).reshape(shape)
    require(np.isfinite(matrix).all() and np.allclose(np.linalg.norm(matrix, axis=1), 1, atol=0.02),
            "invalid_normalized_vectors")
    return matrix


def validate_runtime(report: dict, key: str, profile: str = CANDIDATE_DEPENDENCY_PROFILE) -> None:
    runtime = report["runtime"]
    versions = dependency_versions(profile)
    require(report[key] == dependency_identity(profile)
            and runtime["gpu"] in ("Tesla T4", "NVIDIA Tesla T4", "NVIDIA T4")
            and runtime["compute_capability"] == [7, 5] and runtime["selected_dtype"] == "float16"
            and runtime["torch"] == versions["torch"] and runtime["torchvision"] == versions["torchvision"]
            and runtime["cuda"] == "13.0" and runtime["python"].startswith("3.13.")
            and runtime["production_python_312_profile_validated"] is False, "candidate_runtime_provenance_mismatch")


def verify_rankings(data: bytes, manifest: dict, questions: list[dict], files: dict[str, bytes]) -> tuple[dict, dict]:
    report = parse_json(data)
    rankings = validated_rankings(report, manifest, questions)
    validate_runtime(report, "dependency_profile")
    require(report["profile"] == PROFILE and report["embedding_revision"] == model_pin()["revision"]
            and report["upstream_revision"] == UPSTREAM_REVISION and report["snapshot_checksums_verified"] is True
            and report["labels_used"] is False and report["production_pipeline_verified"] is False,
            "retrieval_scope_mismatch")
    require([item["id"] for item in report["parts"]] == [part["id"] for part in manifest["parts"]],
            "retrieval_parts_mismatch")
    part_indexes = []
    for metadata, part in zip(report["parts"], manifest["parts"], strict=True):
        pages = metadata["pages"]
        validate_pages(pages)
        require(len(pages) == part["page_count"] and len(metadata["image_embeddings"]) == len(pages),
                "retrieval_incomplete_page_evidence")
        prefix = f"retrieval/{part['id']}"
        encoded = files[f"{prefix}/embeddings.npy"]
        require(sha(encoded) == metadata["vectors_sha256"]
                and sha(files[f"{prefix}/index.faiss"]) == metadata["index_sha256"], "retrieval_artifact_checksum_mismatch")
        matrix = checked_matrix(encoded, len(pages))
        index = faiss.IndexFlatIP(2048)
        index.add(matrix)
        part_indexes.append(PartIndex(part["id"], part["original_first"], pages, index))
    encoded_queries = files["query-embeddings.npy"]
    require(sha(encoded_queries) == report["query_vectors_sha256"], "query_vectors_checksum_mismatch")
    query_matrix = checked_matrix(encoded_queries, len(questions))
    for row, vector in zip(questions, query_matrix, strict=True):
        expected = merge_question(part_indexes, vector[None, :])
        for archived, replay in zip(rankings[row["id"]], expected, strict=True):
            require(all(archived[key] == replay[key] for key in ("original_page", "part", "local_page", "rank"))
                    and math.isclose(archived["score"], replay["score"], abs_tol=1e-5), "ranking_replay_mismatch")
    return report, rankings


def check_answer_rows(report: dict, rank_hash: str, retrieval: dict, selections: dict[str, list[int]],
                      references: dict, *, mode: str, profile: str = CANDIDATE_DEPENDENCY_PROFILE) -> dict:
    require(report["completed"] is True and report["mode"] == mode and report["rankings_sha256"] == rank_hash
            and isinstance(report["answers"], list), "generation_run_lineage_mismatch")
    if not selections:
        require(report["generation_executed"] is False and not report["answers"], "unexpected_oracle_answers")
        return {"evaluated_cases": 0}
    validate_runtime(report, "dependencies", profile)
    expected_prompt = CONTRACT_RETRY_PROMPT if mode == "contract_retry" else PROMPT
    model = pin()
    if mode == CANDIDATE_MODE:
        model, manifest_sha = candidate_pin()
        require(report.get("model_file_manifest_sha256") == manifest_sha, "candidate_model_manifest_changed")
        require(report["runtime"]["memory"]["free_gib"] >= 13.5, "candidate_hardware_budget_unverified")
    require(report["profile"] == PROFILE and report["model_revision"] == model["revision"]
            and report["prompt"] == expected_prompt and report["snapshot_checksums_verified"] is True
            and report["generation_executed"] is True and report["independent_grounding_review_complete"] is False
            and report["application_citations_verified"] is False, "generation_scope_mismatch")
    require([row["id"] for row in report["answers"]] == list(selections), "generation_answer_coverage_mismatch")
    manifest = retrieval["corpus"]
    mapping = page_map(manifest)
    images = {part["id"]: part["pages"] for part in retrieval["parts"]}
    review = []
    for row in report["answers"]:
        identifier = row["id"]
        sources = row["sources"]
        require([source["original_page"] for source in sources] == selections[identifier], "generation_sources_changed")
        for source in sources:
            number = source["original_page"]
            part, local = mapping[number]
            expected = str(uuid5(NAMESPACE_URL, f"pixelrag:visual-corpus:{manifest['original_sha256']}:{number}"))
            require(source == {"citation_id": expected, "original_page": number, "part": part, "local_page": local,
                               "sha256": images[part][local - 1]["image"]["sha256"]}, "generation_citation_provenance_mismatch")
        tokens = row["token_usage"]
        grid = tokens["image_grid_thw"]
        require(type(tokens["input_tokens"]) is int and 1 <= tokens["input_tokens"] <= 4096
                and type(tokens["generated_tokens"]) is int and 0 <= tokens["generated_tokens"] <= MAX_NEW_TOKENS
                and type(tokens["eos_reached"]) is bool and len(grid) == len(sources)
                and all(isinstance(g, list) and len(g) == 3 and all(type(v) is int and v > 0 for v in g)
                        and g[0] == 1 and g[1] % 2 == g[2] % 2 == 0
                        and g[1] * g[2] * 256 <= MAX_PIXELS for g in grid), "generation_budget_evidence_invalid")
        try:
            answer = validate_answer(row["raw_output"], sources, tokens["eos_reached"], model_id=model["model_id"])
        except (ValueError, TypeError):
            require(row["output_contract_valid"] is False and "answer" not in row, "generation_contract_was_changed")
            answer = None
        else:
            require(row["output_contract_valid"] is True and row["answer"] == answer, "generation_answer_was_changed")
        cited_pages = [source["original_page"] for source in sources if answer and source["citation_id"] in answer["citation_ids"]]
        groups = references["references"][identifier]["groups"]
        relevant = {page for group in groups for page in group}
        review.append({"id": identifier, "contract_valid": answer is not None,
                       "citation_group_coverage": (sum(bool(set(group).intersection(cited_pages)) for group in groups)
                                                   / len(groups)) if groups else None,
                       "annotated_citation_precision": (len(relevant.intersection(cited_pages)) / len(cited_pages))
                       if cited_pages else None,
                       "unanswerable_abstention": None if groups else bool(answer and answer["answer_status"] == "insufficient_evidence"),
                       "cited_original_pages": cited_pages, "factual_review": "pending"})
    return {"evaluated_cases": len(review), "structurally_valid": sum(row["contract_valid"] for row in review),
            "performance": {"model_load": measurements([report["model_load"]]),
                            "generation": measurements([row["generation"] for row in report["answers"]])},
            "human_grounding_review_complete": False, "rows": review}


def verify_and_import(archive: Path, prepared: Path, destination: Path, expected_bundle: str, *,
                      retrieval_only: bool = False) -> dict:
    manifest = read_json(prepared / "corpus.json")
    page_map(manifest)
    questions = read_json(prepared / "questions.json")
    validate_questions(questions)
    reference_bytes = bounded(prepared / "references.private.json", 2_000_000)
    references = parse_json(reference_bytes)
    files = {"run.json", "rankings.json", "query-embeddings.npy", "generation/answers.json",
             *(f"generation/{row['id']}.json" for row in questions),
             *(f"retrieval/{part['id']}/{name}" for part in manifest["parts"] for name in ("index.faiss", "embeddings.npy"))}
    data = bounded(archive, ARCHIVE_LIMIT)
    members = read_archive(data, files)
    run = parse_json(members["run.json"])
    accepted_statuses = {"completed", "stopped"} if retrieval_only else {"completed"}
    require(run["bundle_sha256"] == expected_bundle and run["mode"] == "retrieved" and run["status"] in accepted_statuses
            and run["production_pipeline_verified"] is False and run["semantic_correctness_verified"] is False,
            "baseline_archive_lineage_mismatch")
    ranking_bytes = members["rankings.json"]
    if retrieval_only:
        require(run.get("retrieval_checkpoint_sha256") == sha(ranking_bytes), "retrieval_checkpoint_unverified")
    retrieval, rankings = verify_rankings(ranking_bytes, manifest, questions, members)
    score = score_retrieval(retrieval, manifest, questions, references)
    score["performance"] = retrieval_measurements(retrieval)
    if retrieval_only:
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, payload in (("retrieval.zip", data), ("rankings.json", ranking_bytes)):
            with (destination / name).open("xb") as handle:
                handle.write(payload)
        write_json(destination / "retrieval-metrics.json", score)
        receipt = {"archive_sha256": sha(data), "faiss_replay_passed": True, "retrieval_only": True,
                   "source_run_status": run["status"], "semantic_correctness_verified": False}
        write_json(destination / "verification.json", receipt)
        return receipt
    answer_bytes = members["generation/answers.json"]
    selections = {item["id"]: [hit["original_page"] for hit in rankings[item["id"]][:EVIDENCE_LIMIT]] for item in questions}
    answers = parse_json(answer_bytes)
    review = check_answer_rows(answers, sha(ranking_bytes), retrieval, selections, references, mode="retrieved")
    require(all(parse_json(members[f"generation/{row['id']}.json"]) == row for row in answers["answers"]),
            "persisted_answer_copy_changed")
    selection = oracle_selection(retrieval, manifest, questions, references)
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, payload in {"baseline.zip": data, "rankings.json": ranking_bytes, "answers.json": answer_bytes}.items():
        with (destination / name).open("xb") as handle:
            handle.write(payload)
    write_json(destination / "retrieval-metrics.json", score)
    write_json(destination / "grounding-review.private.json", review)
    write_json(destination / "review-annotations.private.json", review_template(answer_bytes, reference_bytes))
    write_json(destination / "oracle-selection.json", {"ranking_sha256": sha(ranking_bytes), "selection": selection})
    receipt = {"archive_sha256": sha(data), "faiss_replay_passed": True, "oracle_cases": len(selection),
               "structurally_valid_answers": review["structurally_valid"], "semantic_correctness_verified": False}
    write_json(destination / "verification.json", receipt)
    return receipt


def followup_context(baseline: Path, prepared: Path, expected_bundle: str, *, mode: str,
                     candidate_split: str = "development"):
    require(candidate_split == "development" or (mode == CANDIDATE_MODE and candidate_split == "held_out"),
            "invalid_candidate_split")
    manifest = read_json(prepared / "corpus.json")
    page_map(manifest)
    questions = read_json(prepared / "questions.json")
    validate_questions(questions)
    reference_bytes = bounded(prepared / "references.private.json", 2_000_000)
    references = parse_json(reference_bytes)
    validate_references(references, manifest, questions)
    baseline_bytes = bounded(baseline / "baseline.zip", ARCHIVE_LIMIT)
    receipt = read_json(baseline / "verification.json")
    require(receipt["archive_sha256"] == sha(baseline_bytes) and receipt["faiss_replay_passed"] is True,
            "baseline_receipt_mismatch")
    ranking_bytes = bounded(baseline / "rankings.json", 2_000_000)
    baseline_members = read_archive(baseline_bytes, {
        "run.json", "rankings.json", "query-embeddings.npy", "generation/answers.json",
        *(f"generation/{question['id']}.json" for question in questions),
        *(f"retrieval/{part['id']}/{name}" for part in manifest["parts"] for name in ("index.faiss", "embeddings.npy")),
    })
    baseline_run = parse_json(baseline_members["run.json"])
    require(baseline_members["rankings.json"] == ranking_bytes
            and baseline_run["bundle_sha256"] == expected_bundle
            and baseline_run["mode"] == "retrieved" and baseline_run["status"] == "completed",
            "baseline_rankings_changed")
    retrieval, rankings = verify_rankings(ranking_bytes, manifest, questions, baseline_members)
    baseline_answer_sha = None
    if mode in ("contract_retry", CANDIDATE_MODE):
        baseline_answers = baseline_members["generation/answers.json"]
        baseline_answer_sha = sha(baseline_answers)
        answers = parse_json(baseline_answers)
        sources = {item["id"]: [hit["original_page"] for hit in rankings[item["id"]][:EVIDENCE_LIMIT]] for item in questions}
        check_answer_rows(answers, sha(ranking_bytes), retrieval, sources, references, mode="retrieved")
        require(all(parse_json(baseline_members[f"generation/{row['id']}.json"]) == row for row in answers["answers"]),
                "persisted_answer_copy_changed")
        selections = {row["id"]: sources[row["id"]] for row in answers["answers"]
                      if references["references"][row["id"]]["split"] == candidate_split
                      and (mode == CANDIDATE_MODE or row["output_contract_valid"] is False)}
        require(bool(selections), "no_cases_for_followup")
    else:
        selections = oracle_selection(retrieval, manifest, questions, references)
    return retrieval, ranking_bytes, reference_bytes, selections, baseline_answer_sha


def followup_restoration(run: dict, expected: str | None) -> dict:
    mode = run.get("input_mode")
    digest = run.get("restoration_bundle_sha256")
    require(mode in (None, "cached_workspace", "restored_bundle"), "invalid_followup_input_mode")
    if mode != "restored_bundle":
        require(digest is None, "restored_followup_bundle_mismatch")
        return {}
    if digest is None and run["status"] == "stopped":
        return {"input_mode": mode}
    require(isinstance(expected, str) and re.fullmatch(r"[0-9a-f]{64}", expected)
            and digest == expected, "restored_followup_bundle_mismatch")
    return {"input_mode": mode, "restoration_bundle_sha256": digest}


def verify_and_import_followup(archive: Path, baseline: Path, prepared: Path, destination: Path,
                               expected_bundle: str, *, mode: str, expected_restoration: str | None = None,
                               candidate_split: str = "development", expected_reference: str | None = None,
                               requalified: bool = False) -> dict:
    require(not requalified or (candidate_split == "held_out" and mode in (CANDIDATE_MODE, HELD_OUT_BASELINE_MODE)),
            "invalid_requalified_followup")
    require(mode != HELD_OUT_BASELINE_MODE or requalified, "baseline_comparator_requires_requalification")
    selection_mode = CANDIDATE_MODE if mode == HELD_OUT_BASELINE_MODE else mode
    retrieval, ranking_bytes, reference_bytes, selections, baseline_answer_sha = followup_context(
        baseline, prepared, expected_bundle, mode=selection_mode, candidate_split=candidate_split)
    if candidate_split == "held_out":
        require(sha(reference_bytes) == expected_reference, "held_out_reference_changed")
    references = parse_json(reference_bytes)
    allowed = {"run.json", "generation/answers.json", *(f"generation/{key}.json" for key in selections)}
    data = bounded(archive, ARCHIVE_LIMIT)
    members = read_archive(data, allowed)
    run = parse_json(members["run.json"])
    require(run["bundle_sha256"] == expected_bundle and run["mode"] == mode
            and run["production_pipeline_verified"] is False and run["semantic_correctness_verified"] is False,
            "followup_archive_lineage_mismatch")
    if mode in (CANDIDATE_MODE, HELD_OUT_BASELINE_MODE):
        require(run.get("candidate_split", "development") == candidate_split, "followup_candidate_split_mismatch")
    restoration = followup_restoration(run, expected_restoration)
    profile = CANDIDATE_DEPENDENCY_PROFILE
    if requalified:
        profile = REQUALIFIED_DEPENDENCY_PROFILE
        require(run.get("generation_dependencies") == dependency_identity(profile), "requalified_run_lock_mismatch")
        if run["status"] == "completed":
            require(restoration.get("restoration_bundle_sha256") == expected_restoration
                    and isinstance(expected_restoration, str), "requalified_run_requires_restored_bundle")
            probe = run["locked_preflight"]
            validate_runtime({"runtime": probe, "dependencies": probe["dependency_profile"]}, "dependencies", profile)
    if candidate_split == "held_out" and run["status"] == "stopped":
        code = run.get("failure_code")
        require(isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,120}", code), "invalid_followup_stop_receipt")
        result = {"status": "stopped", "failure_code": code, "candidate_split": candidate_split,
                  "archive_sha256": sha(data), "semantic_correctness_verified": False, **restoration}
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        with (destination / f"{mode}.zip").open("xb") as handle:
            handle.write(data)
        write_json(destination / "verification.json", result)
        return result
    require(run["status"] == "completed", "followup_archive_lineage_mismatch")
    if mode in ("contract_retry", CANDIDATE_MODE, HELD_OUT_BASELINE_MODE):
        require(run.get("baseline_answers_sha256") == baseline_answer_sha, "retry_baseline_answers_changed")
    answer_bytes = members["generation/answers.json"]
    answers = parse_json(answer_bytes)
    rank_hash = sha(ranking_bytes)
    review = check_answer_rows(answers, rank_hash, retrieval, selections, references, mode=mode, profile=profile)
    if mode == CANDIDATE_MODE and not requalified:
        before = bounded(baseline / "answers.json", 2_000_000)
        require(sha(before) == baseline_answer_sha, "candidate_baseline_answers_changed")
        tokens = {row["id"]: row["token_usage"] for row in parse_json(before)["answers"]}
        require(all(all(row["token_usage"][field] == tokens[row["id"]][field]
                        for field in ("input_tokens", "image_grid_thw")) for row in answers["answers"]),
                "candidate_input_processing_changed")
    require(all(parse_json(members[f"generation/{row['id']}.json"]) == row for row in answers["answers"]),
            "persisted_followup_answer_copy_changed")
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for filename, payload in ((f"{mode}.zip", data), ("answers.json", answer_bytes)):
        with (destination / filename).open("xb") as handle:
            handle.write(payload)
    write_json(destination / "grounding-review.private.json", review)
    write_json(destination / "review-annotations.private.json", review_template(answer_bytes, reference_bytes))
    result = {"archive_sha256": sha(data), "baseline_rankings_sha256": rank_hash,
              f"{mode}_cases": len(selections), "semantic_correctness_verified": False, **restoration}
    if mode in (CANDIDATE_MODE, HELD_OUT_BASELINE_MODE):
        result["candidate_split"] = candidate_split
    if requalified:
        result["generation_dependencies"] = run["generation_dependencies"]
    write_json(destination / "verification.json", result)
    return result


def publish_combined_import(verified: Path, destination: Path) -> None:
    for delay in (0.05, 0.15, 0.45, 1.0, None):
        require(not destination.exists() and not destination.is_symlink(), "followup_destination_exists")
        try:
            verified.rename(destination)
            return
        except PermissionError as error:
            # Windows can deny a move temporarily while a freshly written file is in use.
            if delay is None or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)


def verify_pair_inputs(baseline: dict, candidate: dict) -> None:
    keys = ("gpu", "python", "torch", "torchvision", "cuda", "cudnn", "compute_capability", "selected_dtype")
    require(all(baseline["runtime"][key] == candidate["runtime"][key] for key in keys),
            "held_out_pair_runtime_changed")
    for left, right in zip(baseline["answers"], candidate["answers"], strict=True):
        require(left["id"] == right["id"] and left["sources"] == right["sources"]
                and all(left["token_usage"][key] == right["token_usage"][key] for key in ("input_tokens", "image_grid_thw")),
                "held_out_pair_inputs_changed")


def verify_and_import_combined(archive: Path, baseline: Path, prepared: Path, destination: Path,
                               expected_bundle: str, *, expected_restoration: str | None = None,
                               requalified: bool = False, expected_reference: str | None = None) -> dict:
    if requalified:
        required = modes = {"held-out-2b.zip": HELD_OUT_BASELINE_MODE, "candidate-4b.zip": CANDIDATE_MODE}
    else:
        required = {"oracle.zip": "oracle", "contract-retry.zip": "contract_retry"}
        modes = {**required, "candidate-4b.zip": CANDIDATE_MODE}
    data = bounded(archive, ARCHIVE_LIMIT)
    members = read_archive(data, set(modes))
    require(required.keys() <= members.keys(), "combined_followup_members_changed")
    questions = read_json(prepared / "questions.json")
    validate_questions(questions)
    allowed = {"run.json", "generation/answers.json", *(f"generation/{q['id']}.json" for q in questions)}
    result = {"archive_sha256": sha(data), "experiments": {}}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="document-followups-", dir=destination.parent) as directory:
        staging = Path(directory)
        verified = staging / "verified"
        verified.mkdir(mode=0o700)
        for filename, mode in modes.items():
            if filename not in members:
                continue
            nested = members[filename]
            path = staging / filename
            path.write_bytes(nested)
            if requalified:
                imported = verify_and_import_followup(path, baseline, prepared, verified / mode, expected_bundle,
                                                      mode=mode, expected_restoration=expected_restoration,
                                                      candidate_split="held_out", expected_reference=expected_reference,
                                                      requalified=True)
                result["experiments"][mode] = {"status": "completed", **imported}
                continue
            inner = read_archive(nested, allowed)
            run = parse_json(inner["run.json"])
            require(run["bundle_sha256"] == expected_bundle and run["mode"] == mode
                    and run["semantic_correctness_verified"] is False and run["production_pipeline_verified"] is False,
                    "combined_followup_scope_mismatch")
            if mode == CANDIDATE_MODE:
                require(run.get("candidate_split", "development") == "development", "followup_candidate_split_mismatch")
            restoration = followup_restoration(run, expected_restoration)
            if run["status"] == "completed":
                imported = verify_and_import_followup(path, baseline, prepared, verified / mode, expected_bundle,
                                                      mode=mode, expected_restoration=expected_restoration)
                result["experiments"][mode] = {"status": "completed", **imported}
            else:
                code = run.get("failure_code")
                require(run["status"] == "stopped" and isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,120}", code),
                        "invalid_followup_stop_receipt")
                (verified / filename).write_bytes(nested)
                result["experiments"][mode] = {"status": "stopped", "failure_code": code,
                                               "archive_sha256": sha(nested), **restoration}
        (verified / "followups.zip").write_bytes(data)
        if requalified:
            result["paired_inputs_verified"] = all(row["status"] == "completed" for row in result["experiments"].values())
            if result["paired_inputs_verified"]:
                verify_pair_inputs(read_json(verified / HELD_OUT_BASELINE_MODE / "answers.json"),
                                   read_json(verified / CANDIDATE_MODE / "answers.json"))
            result["semantic_correctness_verified"] = False
        write_json(verified / "verification.json", result)
        publish_combined_import(verified, destination)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "prepared", "destination", "bundle-receipt"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--oracle-baseline", type=Path, help="Previously verified baseline directory for an oracle result")
    mode.add_argument("--retry-baseline", type=Path, help="Previously verified baseline directory for a contract-retry result")
    mode.add_argument("--candidate-baseline", type=Path, help="Previously verified baseline directory for a 4B comparison")
    mode.add_argument("--held-out-candidate-baseline", type=Path, help="Previously verified baseline for the held-out 4B comparison")
    mode.add_argument("--requalified-held-out-baseline", type=Path, help="Previously verified frozen baseline for the paired requalified run")
    mode.add_argument("--combined-baseline", type=Path, help="Previously verified baseline directory for a combined result")
    mode.add_argument("--retrieval-only", action="store_true", help="Verify frozen retrieval even if generation stopped")
    args = parser.parse_args()
    try:
        destination = args.destination.resolve()
        require(destination.is_relative_to((ROOT / ".local/evaluation").resolve()), "private_destination_required")
        bundle_receipt = read_json(args.bundle_receipt)
        bundle = bundle_receipt["bundle_sha256"]
        restoration = bundle_receipt.get("restoration_bundle_sha256")
        if args.requalified_held_out_baseline:
            require(bundle_receipt.get("generation_dependencies") == dependency_identity(REQUALIFIED_DEPENDENCY_PROFILE),
                    "requalified_preparation_lock_mismatch")
            receipt = verify_and_import_combined(args.archive, args.requalified_held_out_baseline, args.prepared, destination,
                                                 bundle, expected_restoration=restoration, requalified=True,
                                                 expected_reference=bundle_receipt.get("reference_sha256"))
        elif args.combined_baseline:
            receipt = verify_and_import_combined(args.archive, args.combined_baseline, args.prepared, destination,
                                                 bundle, expected_restoration=restoration)
        elif baseline := args.oracle_baseline or args.retry_baseline or args.candidate_baseline or args.held_out_candidate_baseline:
            scope = "oracle" if args.oracle_baseline else ("contract_retry" if args.retry_baseline else CANDIDATE_MODE)
            receipt = verify_and_import_followup(args.archive, baseline, args.prepared, destination, bundle,
                                                 mode=scope, expected_restoration=restoration,
                                                 candidate_split="held_out" if args.held_out_candidate_baseline else "development",
                                                 expected_reference=bundle_receipt.get("reference_sha256"))
        else:
            receipt = verify_and_import(args.archive, args.prepared, destination, bundle, retrieval_only=args.retrieval_only)
        print({"verified": True, **receipt})
        return 0
    except Exception as error:
        print(f"Visual corpus results could not be verified ({type(error).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
