"""Free T4 visual corpus evaluation with isolated per-document indexes."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import io
import json
from pathlib import Path
import re
import shutil
import sys
from time import perf_counter
from uuid import NAMESPACE_URL, uuid5

import faiss
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))
from document_corpus import (
    EVIDENCE_LIMIT, MAX_PDF_BYTES, bounded, page_map, parse_json, read_json, require, sha,
    validate_questions, validated_rankings, write_json,
)
from colab_retrieval import build_index, digest, render_pages, search, validate_pages
from colab_t4 import (
    CANDIDATE_DEPENDENCY_PROFILE, REQUALIFIED_DEPENDENCY_PROFILE, ColabFP16Embedder, ProbeError,
    checked, dependency_identity, load_fp16, measured, preflight, runtime_modules, verify_dependencies, verify_upstream,
)
from colab_vlm import MAX_NEW_TOKENS, MAX_PIXELS, pin, verify_vlm_snapshot
from pixelrag_ai.config import Settings, UPSTREAM_REVISION
from pixelrag_ai.model_snapshot import (
    SnapshotError, _root, _verify_file, _verify_file_set, model_pin, prepare_pinned_files, verify_snapshot,
)
from pixelrag_ai.models import AnswerResponse
from pixelrag_ai.vlm import SYSTEM_PROMPT, SYSTEM_PROMPT_SHA256, SYSTEM_PROMPT_VERSION

PROMPT = {"version": SYSTEM_PROMPT_VERSION, "sha256": SYSTEM_PROMPT_SHA256}
CONTRACT_RETRY_SYSTEM = SYSTEM_PROMPT + (
    "\n\nThe first response failed the output contract. Return exactly one JSON object with content, "
    "answer_status, and citation_ids. Use each supporting supplied citation ID at most once. "
    "If the images are insufficient, set answer_status to insufficient_evidence and citation_ids to []."
)
CONTRACT_RETRY_PROMPT = {"version": "visual-grounding-contract-retry-v1", "sha256": sha(CONTRACT_RETRY_SYSTEM.encode())}
PROFILE = "colab-t4-document-visual-baseline-v1"
PAGE_BYTES = 20_971_520
CANDIDATE_PIN = ROOT / "notebooks/vlm-candidate-qwen3-vl-4b.json"
CANDIDATE_MODE = "candidate_4b"
HELD_OUT_BASELINE_MODE = "held_out_2b"


def candidate_pin() -> tuple[dict, str]:
    data = bounded(CANDIDATE_PIN, 20_000)
    return parse_json(data), sha(data)


def prepare_candidate_snapshot(snapshot: Path, model: dict, free_gib: float, *, download: bool) -> None:
    require(free_gib >= 13.5, "candidate_needs_13_5_gib_free_vram")
    root = _root(snapshot, model)
    if download and not (root.is_dir() and all((root / item["path"]).is_file() for item in model["files"])):
        root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(shutil.disk_usage(root.parent).free >= 12 * 1024**3, "candidate_needs_12_gib_free_disk")
        root, _ = prepare_pinned_files(root, model)
    _verify_file_set(root, model)
    for item in model["files"]:
        _verify_file(root, item)
    config = read_json(root / "config.json")
    require(config.get("architectures") == [model["architecture"]] and config.get("model_type") == "qwen3_vl"
            and not config.get("auto_map"), "candidate_snapshot_identity_mismatch")


@dataclass
class PartIndex:
    part_id: str
    original_first: int
    pages: list[dict]
    index: faiss.IndexFlatIP


def read_inputs(directory: Path, *, restored_evidence: bool = False) -> tuple[dict, list[dict]]:
    require(directory.is_dir() and not directory.is_symlink(), "unsafe_input_directory")
    manifest = read_json(directory / "corpus.json")
    page_map(manifest)
    questions = read_json(directory / "questions.json")
    validate_questions(questions)
    expected = {"corpus.json", "questions.json"}
    if not restored_evidence:
        expected.update(part["filename"] for part in manifest["parts"])
    require({path.name for path in directory.iterdir()} == expected, "unexpected_corpus_input_members")
    if not restored_evidence:
        for part in manifest["parts"]:
            data = bounded(directory / part["filename"], MAX_PDF_BYTES)
            require(data.startswith(b"%PDF-") and sha(data) == part["sha256"], "subset_checksum_mismatch")
    return manifest, questions


def merge_question(parts: list[PartIndex], vector: np.ndarray) -> list[dict]:
    """Exact merge of independently searched indexes with comparable model scores."""
    candidates = []
    for part in parts:
        for hit in search(part.index, part.pages, vector):
            candidates.append({"part": part.part_id, "local_page": hit["page_number"],
                               "original_page": part.original_first + hit["page_number"] - 1, "score": hit["score"]})
    candidates.sort(key=lambda hit: (-hit["score"], hit["original_page"]))
    return [{**hit, "rank": rank} for rank, hit in enumerate(candidates[:5], 1)]


def gpu_preflight(profile: str = CANDIDATE_DEPENDENCY_PROFILE) -> tuple[object, dict, dict]:
    identities = verify_dependencies(profile)
    torch, vision = runtime_modules()
    return torch, identities, preflight(torch, vision, dependency_profile=profile)


def run_retrieval(inputs: Path, snapshot: Path, output: Path) -> None:
    manifest, questions = read_inputs(inputs)
    torch, dependencies, runtime = gpu_preflight()
    verify_upstream()
    verify_snapshot(snapshot)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    model = model_pin()
    embedder = ColabFP16Embedder(Settings(model_path=str(snapshot), model_revision=model["revision"]))
    _, load = measured(torch, embedder._load)
    indexes = []
    part_reports = []
    for part in manifest["parts"]:
        directory = output / part["id"]
        started = perf_counter()
        pages, pdf = render_pages(inputs / part["filename"], directory, part["page_count"])
        render_time = perf_counter() - started
        require(pdf["sha256"] == part["sha256"], "rendered_subset_identity_changed")
        vectors = []
        stats = []
        for page in pages:
            image = directory / page["image"]["path"]
            require(digest(image) == page["image"]["sha256"], "rendered_page_changed")
            vector, timing = measured(torch, lambda: checked(embedder.images([image])))
            vectors.append(vector[0])
            stats.append(timing)
            print(f"Embedded {sum(len(item.pages) for item in indexes) + len(vectors)}/{manifest['page_count']}", flush=True)
        matrix = np.stack(vectors)
        index = build_index(matrix, pages)
        stored = index.reconstruct_n(0, index.ntotal)
        index_path = directory / "index.faiss"
        with index_path.open("xb") as stream:
            stream.write(faiss.serialize_index(index).tobytes())
        index_bytes = bounded(index_path, 1_000_000)
        reloaded = faiss.deserialize_index(np.frombuffer(index_bytes, dtype=np.uint8))
        require(reloaded.d == 2048 and reloaded.ntotal == len(pages)
                and np.array_equal(reloaded.reconstruct_n(0, reloaded.ntotal), stored), "faiss_roundtrip_mismatch")
        np.save(directory / "embeddings.npy", stored, allow_pickle=False)
        indexes.append(PartIndex(part["id"], part["original_first"], pages, reloaded))
        part_reports.append({"id": part["id"], "pages": pages, "render_wall_seconds": render_time,
                             "image_embeddings": stats, "index_sha256": sha(index_bytes),
                             "vectors_sha256": digest(directory / "embeddings.npy")})
    rows = []
    query_vectors = []
    for item in questions:
        vector, timing = measured(torch, lambda: checked(embedder.query(item["query"])))
        query_vectors.append(vector[0])
        start = perf_counter()
        hits = merge_question(indexes, vector)
        rows.append({**item, "hits": hits, "query_embedding": timing, "faiss_wall_seconds": perf_counter() - start})
    np.save(output / "query-embeddings.npy", np.stack(query_vectors), allow_pickle=False)
    report = {"schema_version": 1, "profile": PROFILE, "completed": True, "corpus": manifest,
              "runtime": runtime, "dependency_profile": dependencies, "embedding_revision": model["revision"],
              "upstream_revision": UPSTREAM_REVISION, "snapshot_checksums_verified": True, "model_load": load,
              "parts": part_reports, "queries": rows, "query_vectors_sha256": digest(output / "query-embeddings.npy"),
              "labels_used": False, "production_pipeline_verified": False}
    validated_rankings(report, manifest, questions)
    write_json(output / "rankings.json", report)


def evidence_view(manifest: dict, original_page: int, image: dict, directory: Path) -> tuple[dict, bytes]:
    mapping = page_map(manifest)
    require(type(original_page) is int and original_page in mapping, "invalid_original_page")
    part, local_page = mapping[original_page]
    require(image["path"] == f"pages/page-{local_page}.png", "invalid_evidence_path")
    path = directory / part / image["path"]
    require(not path.parent.is_symlink() and not path.parent.parent.is_symlink(), "unsafe_evidence_directory")
    data = bounded(path, PAGE_BYTES)
    require(sha(data) == image["sha256"], "generation_image_checksum_mismatch")
    citation_id = str(uuid5(NAMESPACE_URL, f"pixelrag:visual-corpus:{manifest['original_sha256']}:{original_page}"))
    return {"citation_id": citation_id, "original_page": original_page, "part": part,
            "local_page": local_page, "sha256": image["sha256"]}, data


def load_selection(path: Path, ranking_bytes: bytes, manifest: dict, rankings: dict) -> dict[str, list[int]]:
    selection = read_json(path)
    require(isinstance(selection, dict) and set(selection) == {"ranking_sha256", "selection"}
            and selection["ranking_sha256"] == sha(ranking_bytes)
            and isinstance(selection["selection"], dict)
            and set(selection["selection"]) <= set(rankings), "oracle_ranking_mismatch")
    mapping = page_map(manifest)
    for pages in selection["selection"].values():
        require(isinstance(pages, list) and 1 <= len(pages) <= EVIDENCE_LIMIT
                and all(type(page) is int and page in mapping for page in pages)
                and len(set(pages)) == len(pages), "invalid_oracle_pages")
    return selection["selection"]


def validate_answer(raw: str, sources: list[dict], stopped: bool, *, model_id: str | None = None) -> dict:
    require(stopped, "generation_no_eos")
    require(0 < len(raw) <= 16_000, "answer_size_limit")
    value = parse_json(raw.encode("utf-8"))
    require(isinstance(value, dict) and set(value) == {"content", "answer_status", "citation_ids"},
            "answer_schema_mismatch")
    parsed = AnswerResponse.model_validate({**value, "model": model_id or pin()["model_id"]})
    citations = [str(uid) for uid in parsed.citation_ids]
    require(bool(parsed.content.strip()) and len(citations) == len(set(citations))
            and set(citations) <= {row["citation_id"] for row in sources}
            and bool(citations) == (parsed.answer_status == "grounded"), "answer_citation_mismatch")
    return parsed.model_dump(mode="json")


def generate(torch, model, processor, question: str, evidence: list[tuple[dict, bytes]], *,
             system_prompt: str = SYSTEM_PROMPT) -> tuple[str, dict]:
    require(1 <= len(evidence) <= EVIDENCE_LIMIT, "generation_evidence_limit")
    with ExitStack() as scope:
        content = [{"type": "text", "text": f"Question: {question}"}]
        for source, data in evidence:
            # Only selected images and an opaque handle enter the prompt.
            content.append({"type": "text", "text": f"Citation ID: {source['citation_id']}"})
            page = scope.enter_context(Image.open(io.BytesIO(data), formats=["PNG"]))
            require(page.width * page.height <= 25_000_000, "generation_source_pixel_limit")
            image = scope.enter_context(page.convert("RGB"))
            content.append({"type": "image", "image": image})
        messages = [{"role": "system", "content": [{"type": "text", "text": system_prompt}]},
                    {"role": "user", "content": content}]
        inputs = processor.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt",
            images_kwargs={"min_pixels": 65_536, "max_pixels": MAX_PIXELS},
        ).to("cuda:0")
        count = inputs["input_ids"].shape[-1]
        grid = inputs["image_grid_thw"].tolist()
        require(count <= 4096 and len(grid) == len(evidence)
                and all(len(row) == 3 and row[0] == 1 and row[1] > 0 and row[2] > 0
                        and row[1] % 2 == row[2] % 2 == 0
                        and row[1] * row[2] * 256 <= MAX_PIXELS for row in grid), "generation_input_budget_exceeded")

        def finite_logits(_token_ids, scores):
            require(not (torch.isnan(scores).any().item() or torch.isposinf(scores).any().item())
                    and torch.isfinite(scores).any(dim=-1).all().item(), "nonfinite_generation_logits")
            return scores

        with torch.inference_mode():
            output = model.generate(**inputs, do_sample=False, max_new_tokens=MAX_NEW_TOKENS,
                                    logits_processor=[finite_logits])
        tokens = output[0, count:]
        eos = model.generation_config.eos_token_id
        eos_ids = eos if isinstance(eos, list) else [eos]
        return processor.decode(tokens, skip_special_tokens=True), {
            "input_tokens": int(count), "generated_tokens": len(tokens), "image_grid_thw": grid,
            "eos_reached": len(tokens) > 0 and int(tokens[-1].item()) in eos_ids,
        }


def run_generation(inputs: Path, snapshot: Path, retrieval: Path, output: Path, oracle: Path | None = None, *,
                   contract_retry: Path | None = None, candidate_4b: Path | None = None,
                   download_candidate: bool = False, restored_evidence: bool = False,
                   held_out_2b: Path | None = None, requalified: bool = False) -> None:
    require(sum(mode is not None for mode in (oracle, contract_retry, candidate_4b, held_out_2b)) <= 1,
            "generation_modes_are_exclusive")
    require(not download_candidate or candidate_4b is not None, "candidate_download_needs_comparison")
    require(not restored_evidence or any(mode is not None for mode in (oracle, contract_retry, candidate_4b, held_out_2b)),
            "restored_evidence_requires_followup")
    require(not requalified or (restored_evidence and (candidate_4b is not None or held_out_2b is not None)),
            "requalified_requires_restored_comparison")
    require(held_out_2b is None or requalified, "held_out_comparator_requires_requalified_profile")
    manifest, questions = read_inputs(inputs, restored_evidence=restored_evidence)
    ranking_bytes = bounded(retrieval / "rankings.json", 2_000_000)
    ranking_report = parse_json(ranking_bytes)
    rankings = validated_rankings(ranking_report, manifest, questions)
    require(ranking_report["profile"] == PROFILE and ranking_report["labels_used"] is False
            and ranking_report["embedding_revision"] == model_pin()["revision"]
            and ranking_report["upstream_revision"] == UPSTREAM_REVISION
            and ranking_report["snapshot_checksums_verified"] is True, "retrieval_identity_mismatch")
    parts = ranking_report["parts"]
    require([part["id"] for part in parts] == [part["id"] for part in manifest["parts"]], "rendered_parts_changed")
    images = {}
    for part, identity in zip(parts, manifest["parts"], strict=True):
        validate_pages(part["pages"])
        require(len(part["pages"]) == identity["page_count"], "incomplete_rendered_pages")
        images.update({identity["original_first"] + page["row"]: page["image"] for page in part["pages"]})
    retrieved = {identifier: [row["original_page"] for row in hits[:EVIDENCE_LIMIT]] for identifier, hits in rankings.items()}
    mode, prompt, system_prompt = "retrieved", PROMPT, SYSTEM_PROMPT
    selected = retrieved
    if oracle is not None:
        mode = "oracle"
        selected = load_selection(oracle, ranking_bytes, manifest, rankings)
    elif contract_retry is not None:
        mode, prompt, system_prompt = "contract_retry", CONTRACT_RETRY_PROMPT, CONTRACT_RETRY_SYSTEM
        selected = load_selection(contract_retry, ranking_bytes, manifest, rankings)
        require(bool(selected) and all(pages == retrieved[identifier] for identifier, pages in selected.items()),
                "retry_retrieved_sources_changed")
    elif (comparison := candidate_4b or held_out_2b) is not None:
        mode = CANDIDATE_MODE if candidate_4b is not None else HELD_OUT_BASELINE_MODE
        selected = load_selection(comparison, ranking_bytes, manifest, rankings)
        require(bool(selected) and all(pages == retrieved[identifier] for identifier, pages in selected.items()),
                "candidate_retrieved_sources_changed")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    if not selected:
        write_json(output / "answers.json", {"completed": True, "mode": mode, "rankings_sha256": sha(ranking_bytes),
                                             "generation_executed": False, "answers": []})
        return
    if requalified:
        require(ranking_report["dependency_profile"] == dependency_identity(CANDIDATE_DEPENDENCY_PROFILE),
                "historical_retrieval_dependency_profile_mismatch")
        torch, dependencies, runtime = gpu_preflight(REQUALIFIED_DEPENDENCY_PROFILE)
    else:
        torch, dependencies, runtime = gpu_preflight()
        require(dependencies == ranking_report["dependency_profile"], "generation_dependency_profile_mismatch")
    identity = {}
    model = pin()
    if candidate_4b is None:
        verify_vlm_snapshot(snapshot)
    else:
        model, manifest_sha = candidate_pin()
        prepare_candidate_snapshot(snapshot, model, runtime["memory"]["free_gib"], download=download_candidate)
        identity["model_file_manifest_sha256"] = manifest_sha
    model_id, model_revision = model["model_id"], model["revision"]
    from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
    (model, processor), load = measured(torch, lambda: load_fp16(
        torch, snapshot, Qwen3VLForConditionalGeneration, AutoProcessor,
    ))
    results = []
    for item in questions:
        if item["id"] not in selected:
            continue
        evidence = [evidence_view(manifest, page, images[page], retrieval) for page in selected[item["id"]]]
        sources = [source for source, _ in evidence]
        (raw, tokens), stats = measured(torch, lambda: generate(torch, model, processor, item["query"], evidence,
                                                               system_prompt=system_prompt))
        row = {"id": item["id"], "sources": sources, "token_usage": tokens, "generation": stats, "raw_output": raw}
        try:
            row["answer"] = validate_answer(raw, sources, tokens["eos_reached"], model_id=model_id)
            row["output_contract_valid"] = True
        except (TypeError, ValueError):
            row.update(output_contract_valid=False, error_code="answer_contract_failed")
        write_json(output / f"{item['id']}.json", row)
        results.append(row)
        print(f"Generated {len(results)}/{len(selected)} ({mode})", flush=True)
    write_json(output / "answers.json", {"schema_version": 1, "completed": True, "profile": PROFILE,
        "mode": mode, "rankings_sha256": sha(ranking_bytes), "dependencies": dependencies, "runtime": runtime,
        "prompt": prompt, "model_revision": model_revision, "snapshot_checksums_verified": True, **identity,
        "model_load": load, "generation_executed": True, "independent_grounding_review_complete": False,
        "application_citations_verified": False, "answers": results})


def safe_failure_code(error: Exception) -> str:
    if isinstance(error, (ProbeError, SnapshotError)) and re.fullmatch(r"[a-z0-9_]{1,80}", str(error)):
        return str(error)
    if type(error) is ValueError and str(error) in {
        "candidate_needs_13_5_gib_free_vram", "candidate_needs_12_gib_free_disk", "candidate_snapshot_identity_mismatch",
        "generation_dependency_profile_mismatch", "generation_input_budget_exceeded", "retrieval_identity_mismatch",
        "oracle_ranking_mismatch", "invalid_oracle_pages", "candidate_retrieved_sources_changed",
        "retry_retrieved_sources_changed", "rendered_page_changed", "generation_image_checksum_mismatch",
        "unsafe_evidence_directory", "invalid_evidence_path", "missing_or_unsafe_input",
    }:
        return str(error)
    if type(error).__name__ == "OutOfMemoryError":
        return "cuda_out_of_memory"
    return "unexpected_child_failure"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("retrieve", "generate"))
    for name in ("inputs", "snapshot", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--retrieval", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--oracle", type=Path)
    mode.add_argument("--contract-retry", type=Path)
    mode.add_argument("--candidate-4b", type=Path)
    mode.add_argument("--held-out-2b", type=Path)
    parser.add_argument("--download-candidate", action="store_true")
    parser.add_argument("--restored-evidence", action="store_true")
    parser.add_argument("--requalified", action="store_true")
    args = parser.parse_args()
    try:
        if args.stage == "retrieve":
            require(all(value is None for value in (args.oracle, args.contract_retry, args.candidate_4b,
                                                  args.held_out_2b, args.retrieval))
                    and not (args.download_candidate or args.restored_evidence or args.requalified), "retrieval_rejects_labels")
            run_retrieval(args.inputs, args.snapshot, args.output)
        else:
            require(args.retrieval is not None, "retrieval_artifacts_required")
            run_generation(args.inputs, args.snapshot, args.retrieval, args.output, args.oracle, contract_retry=args.contract_retry,
                           candidate_4b=args.candidate_4b, download_candidate=args.download_candidate,
                           restored_evidence=args.restored_evidence, held_out_2b=args.held_out_2b, requalified=args.requalified)
        return 0
    except Exception as error:
        print(json.dumps({"code": safe_failure_code(error), "stage": args.stage}), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
