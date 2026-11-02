"""Real all-page Colab retrieval. Ground truth is accepted only after search."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import faiss
import numpy as np
from PIL import Image

from colab_t4 import (
    ColabFP16Embedder, ProbeError, checked, check_model_imports, measured, memory,
    dependency_identity, preflight, runtime_modules, verify_dependencies, verify_upstream,
)
from pixelrag_ai.config import Settings, UPSTREAM_REVISION
from pixelrag_ai.engine import checked_vectors
from pixelrag_ai.model_snapshot import SnapshotError, model_pin, verify_snapshot

LEGACY_PROFILE = "colab-t4-fp16-pages-v1"
PROFILE = "colab-t4-fp16-pages-v2"


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def validate_pages(pages: list[dict]) -> None:
    if not isinstance(pages, list) or not 1 <= len(pages) <= 100:
        raise ProbeError("invalid_page_coverage")
    for row, page in enumerate(pages):
        try:
            image = page["image"]
            valid = (
                type(page["row"]) is int and page["row"] == row
                and type(page["page_number"]) is int and page["page_number"] == row + 1
                and image["path"] == f"pages/page-{row + 1}.png"
                and re.fullmatch(r"[0-9a-f]{64}", image["sha256"])
                and type(image["width"]) is int and type(image["height"]) is int
                and image["width"] > 0 and image["height"] > 0
                and image["width"] * image["height"] <= 25_000_000
            )
        except (KeyError, TypeError):
            valid = False
        if not valid:
            raise ProbeError("invalid_page_mapping")


def render_pages(source: Path, output: Path, expected_pages: int = 20) -> tuple[list[dict], dict]:
    if type(expected_pages) is not int or not 1 <= expected_pages <= 100:
        raise ProbeError("invalid_expected_page_count")
    if source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= 52_428_800:
        raise ProbeError("invalid_pdf_input")
    with source.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ProbeError("pdf_required_for_retrieval")
    directory = output / "pages"
    if directory.exists():
        raise ProbeError("render_output_already_exists")
    subprocess.run([
        sys.executable, "-m", "pixelrag_ai.render_worker", str(source), str(directory),
        "100", "25000000", "200", "536870912",
    ], check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rendered = json.loads((directory / "render.json").read_text(encoding="utf-8"))
    if len(rendered) != expected_pages:
        raise ProbeError("pdf_page_count_mismatch")
    pages = []
    for row, item in enumerate(rendered):
        number = row + 1
        if item["page_number"] != number or item["filename"] != f"page-{number}.png":
            raise ProbeError("invalid_rendered_page_mapping")
        path = directory / item["filename"]
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 20_971_520:
            raise ProbeError("invalid_rendered_image")
        with Image.open(path) as image:
            if image.format != "PNG" or image.size != (item["width"], item["height"]):
                raise ProbeError("rendered_dimensions_mismatch")
            image.verify()
        pages.append({"row": row, "page_number": number, "image": {
            "path": f"pages/{path.name}", "sha256": digest(path),
            "width": item["width"], "height": item["height"],
        }})
    validate_pages(pages)
    return pages, {"sha256": digest(source), "page_count": len(pages), "dpi": 200}


def build_index(vectors: np.ndarray, pages: list[dict]):
    validate_pages(pages)
    vectors = checked_vectors(vectors, len(pages), 2048)
    index = faiss.IndexFlatIP(2048)
    index.add(vectors)
    return index


def search(index, pages: list[dict], query: np.ndarray, top_k: int = 5) -> list[dict]:
    validate_pages(pages)
    if not isinstance(index, faiss.IndexFlatIP) or index.ntotal != len(pages) or index.d != 2048:
        raise ProbeError("index_mapping_mismatch")
    if type(top_k) is not int or not 1 <= top_k <= 5:
        raise ProbeError("invalid_top_k")
    query = checked_vectors(query, 1, 2048)
    # Search every row in this <=100-page exact index so ties can be ordered
    # reproducibly by original page number. No label participates in ranking.
    scores, rows = index.search(query, index.ntotal)
    candidates = []
    for score, row in zip(scores[0], rows[0], strict=True):
        if row < 0 or not np.isfinite(score):
            raise ProbeError("invalid_faiss_result")
        candidates.append((float(np.clip(score, -1, 1)), pages[int(row)]))
    candidates.sort(key=lambda value: (-value[0], value[1]["page_number"]))
    return [{"rank": rank, "row": page["row"], "page_number": page["page_number"],
             "score": score, "image": dict(page["image"])}
            for rank, (score, page) in enumerate(candidates[:top_k], 1)]


def evaluate_hits(hits: list[dict], relevant_pages: list[int]) -> dict:
    """Post-search labels only. Empty labels mean unknown, not a failed retrieval."""
    if not isinstance(relevant_pages, list) or len(set(relevant_pages)) != len(relevant_pages) or any(
        type(page) is not int or not 1 <= page <= 100 for page in relevant_pages
    ):
        raise ProbeError("invalid_ground_truth")
    if len(hits) > 5 or any(hit["rank"] != rank for rank, hit in enumerate(hits, 1)):
        raise ProbeError("invalid_evaluation_hits")
    expected = set(relevant_pages)
    result = {"evaluated": bool(expected), "relevant_pages": list(relevant_pages)}
    for k in (1, 3, 5):
        found = expected.intersection(hit["page_number"] for hit in hits[:k])
        result[f"hit_at_{k}"] = bool(found) if expected else None
        result[f"recall_at_{k}"] = len(found) / len(expected) if expected else None
    ranks = [hit["rank"] for hit in hits if hit["page_number"] in expected]
    result["reciprocal_rank_at_5"] = (1 / min(ranks) if ranks else 0.0) if expected else None
    return result


def evaluate_report(report: dict, labels: dict[str, list[int]]) -> dict:
    """Attach labels to an already-persisted ranking without changing its hits."""
    validate_pages(report["pages"])
    if not report.get("completed") or report["pdf"]["page_count"] != len(report["pages"]):
        raise ProbeError("incomplete_retrieval_report")
    validate_queries([{"id": q["id"], "query": q["query"]} for q in report["queries"]])
    ids = {query["id"] for query in report["queries"]}
    if not set(labels) <= ids:
        raise ProbeError("unknown_labelled_query")
    queries = []
    for query in report["queries"]:
        hits = query["hits"]
        if len(hits) != min(5, len(report["pages"])) or len({hit["row"] for hit in hits}) != len(hits):
            raise ProbeError("incomplete_evaluation_hits")
        for rank, hit in enumerate(hits, 1):
            row = hit["row"]
            if (type(row) is not int or not 0 <= row < len(report["pages"])
                or hit["rank"] != rank or hit["page_number"] != report["pages"][row]["page_number"]
                or hit["image"] != report["pages"][row]["image"] or not np.isfinite(hit["score"])):
                raise ProbeError("invalid_evaluation_page_mapping")
        if hits != sorted(hits, key=lambda hit: (-hit["score"], hit["page_number"])):
            raise ProbeError("evaluation_ranking_changed")
        relevant = labels.get(query["id"], [])
        if any(page > report["pdf"]["page_count"] for page in relevant):
            raise ProbeError("ground_truth_page_out_of_range")
        queries.append({**query, "evaluation": evaluate_hits(query["hits"], relevant)})
    scored = [query["evaluation"] for query in queries if query["evaluation"]["evaluated"]]
    metric_names = [f"{name}_at_{k}" for k in (1, 3, 5) for name in ("hit", "recall")] + ["reciprocal_rank_at_5"]
    means = {key: sum(item[key] for item in scored) / len(scored) if scored else None for key in metric_names}
    return {**report, "queries": queries, "semantic_metrics_evaluated": bool(scored), "evaluation_summary": {
        "labelled_queries": len(scored), "total_queries": len(queries), "means": means,
        "pending_query_ids": [q["id"] for q in queries if not q["evaluation"]["evaluated"]],
        "labels_used_for_index_or_search": False,
    }}


def validate_queries(queries: list[dict]) -> None:
    if not isinstance(queries, list) or not 1 <= len(queries) <= 10:
        raise ProbeError("invalid_queries")
    ids = set()
    for query in queries:
        if (not isinstance(query, dict) or set(query) != {"id", "query"}
            or not isinstance(query["id"], str) or not re.fullmatch(r"[a-z0-9_-]{1,64}", query["id"])
            or query["id"] in ids or not isinstance(query["query"], str)
            or not 1 <= len(query["query"].strip()) <= 8000):
            raise ProbeError("invalid_queries_or_injected_labels")
        ids.add(query["id"])


def preview_bytes(output: Path, hit: dict) -> bytes:
    number = hit["page_number"]
    if type(number) is not int or not 1 <= number <= 100 or hit["image"]["path"] != f"pages/page-{number}.png":
        raise ProbeError("unsafe_preview_path")
    path = output / hit["image"]["path"]
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 20_971_520:
        raise ProbeError("invalid_preview")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != hit["image"]["sha256"]:
        raise ProbeError("preview_checksum_mismatch")
    return data


def run(snapshot: Path, source: Path, queries: list[dict], output: Path, expected_pages: int = 20) -> dict:
    validate_queries(queries)  # No labels are accepted in this input schema.
    dependencies = verify_dependencies()
    torch, vision = runtime_modules()
    runtime = preflight(torch, vision)
    check_model_imports()
    verify_snapshot(snapshot)
    verify_upstream()
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    indexing_started = time.perf_counter()
    started = time.perf_counter()
    pages, pdf = render_pages(source, output, expected_pages)
    render_seconds = time.perf_counter() - started
    embedder = ColabFP16Embedder(Settings(model_path=str(snapshot), model_revision=model_pin()["revision"]))
    _, load_stats = measured(torch, embedder._load)
    vectors, page_stats = [], []
    for page in pages:
        image = output / page["image"]["path"]
        if digest(image) != page["image"]["sha256"]:
            raise ProbeError("page_checksum_mismatch")
        value, stats = measured(torch, lambda: checked(embedder.images([image])))
        vectors.append(value[0])
        page_stats.append({"page_number": page["page_number"], **stats})
        progress = {"stage": "embedding_pages", "embedded_pages": len(vectors), "total_pages": len(pages)}
        write_json(output / "progress.json", progress)
        print(json.dumps(progress), flush=True)
    matrix = checked_vectors(np.stack(vectors), len(pages), 2048)
    started = time.perf_counter()
    index = build_index(matrix, pages)
    build_seconds = time.perf_counter() - started
    started = time.perf_counter()
    index_path = output / "index.faiss"
    index_path.write_bytes(faiss.serialize_index(index).tobytes())
    index_sha = digest(index_path)
    index = faiss.deserialize_index(np.frombuffer(index_path.read_bytes(), dtype=np.uint8))
    if index.ntotal != len(pages) or index.d != 2048 or digest(index_path) != index_sha:
        raise ProbeError("persisted_index_mismatch")
    persist_seconds = time.perf_counter() - started
    index_seconds = time.perf_counter() - indexing_started
    query_results, query_vectors = [], []
    for question in queries:
        query, stats = measured(torch, lambda: checked(embedder.query(question["query"])))
        started = time.perf_counter()
        hits = search(index, pages, query)
        search_seconds = time.perf_counter() - started
        query_results.append({**question, "hits": hits, "embedding": stats,
                              "search_wall_seconds": search_seconds,
                              "query_wall_seconds": stats["wall_seconds"] + search_seconds})
        query_vectors.append(query[0])
    np.savez_compressed(output / "embeddings.npz", pages=matrix, queries=np.stack(query_vectors))
    stages = [load_stats, *page_stats, *(q["embedding"] for q in query_results)]
    summary = {key: max(stage["memory_after"][key] for stage in stages)
               for key in ("peak_allocated_gib", "peak_reserved_gib")}
    summary["min_sampled_free_gib"] = min(stage[point]["free_gib"] for stage in stages for point in ("memory_before", "memory_after"))
    report = {
        "schema_version": 1, "completed": True, "profile": PROFILE, "runtime": runtime,
        "dependency_profile": dependencies,
        "model_id": model_pin()["model_id"], "model_revision": model_pin()["revision"],
        "upstream_revision": UPSTREAM_REVISION, "snapshot_checksums_verified": True,
        "pdf": pdf, "pages": pages, "page_vector_shape": list(matrix.shape),
        "index": {"type": "IndexFlatIP", "metric": "normalized-inner-product-cosine",
                  "path": "index.faiss", "sha256": index_sha, "count": index.ntotal, "dimension": index.d},
        "timings": {"render_wall_seconds": render_seconds, "model_load": load_stats,
                    "page_embeddings_wall_seconds": sum(item["wall_seconds"] for item in page_stats),
                    "faiss_build_wall_seconds": build_seconds, "index_persist_wall_seconds": persist_seconds,
                    "indexing_including_model_load_wall_seconds": index_seconds,
                    "indexing_excluding_model_load_wall_seconds": max(0, index_seconds - load_stats["wall_seconds"])},
        "per_page_embeddings": page_stats, "gpu_memory_summary": summary, "queries": query_results,
        "embeddings": {"path": "embeddings.npz", "sha256": digest(output / "embeddings.npz"), "storage_dtype": "float32"},
        "tile_retrieval_enabled": False, "labels_used_for_index_or_search": False,
        "semantic_metrics_evaluated": False, "vlm_answer_evaluated": False,
        "packages": {name: importlib.metadata.version(name) for name in ("transformers", "numpy", "faiss-cpu", "pixelrag")},
    }
    # Raw rankings are persisted BEFORE any ground truth is read by the notebook.
    write_json(output / "retrieval.json", report)
    write_json(output / "progress.json", {"stage": "completed", "embedded_pages": len(pages), "queries": len(queries)})
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--queries", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--expected-pages", type=int, default=20)
    parser.add_argument("--evaluate-report", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--evaluation-output", type=Path)
    args = parser.parse_args()
    try:
        if args.evaluate_report is not None:
            if args.labels is None or args.evaluation_output is None:
                parser.error("Post-search evaluation requires labels and an evaluation output file.")
            if args.evaluate_report.stat().st_size > 5_000_000 or args.labels.stat().st_size > 100_000:
                raise ProbeError("evaluation_file_too_large")
            report = evaluate_report(json.loads(args.evaluate_report.read_text(encoding="utf-8")),
                                     json.loads(args.labels.read_text(encoding="utf-8")))
            report["retrieval_report_sha256"] = digest(args.evaluate_report)
            report["ground_truth_pdf_sha256"] = report["pdf"]["sha256"]
            if args.evaluation_output.resolve() == args.evaluate_report.resolve():
                raise ProbeError("raw_retrieval_report_must_be_preserved")
            write_json(args.evaluation_output, report)
            print(json.dumps({"evaluation_completed": True, **report["evaluation_summary"]}), flush=True)
            return
        if any(value is None for value in (args.model_path, args.input, args.queries, args.output)):
            parser.error("Retrieval requires model path, PDF input, queries and a fresh output directory.")
        if args.queries.stat().st_size > 100_000:
            raise ProbeError("queries_file_too_large")
        report = run(args.model_path, args.input, json.loads(args.queries.read_text(encoding="utf-8")), args.output, args.expected_pages)
    except Exception as exc:
        code = str(exc) if isinstance(exc, (ProbeError, SnapshotError)) else (
            "gpu_out_of_memory" if type(exc).__name__ == "OutOfMemoryError" else "retrieval_experiment_failed")
        failure = {"completed": False, "code": code}
        try:
            torch = sys.modules.get("torch")
            if torch is not None and torch.cuda.is_available():
                failure["memory"] = memory(torch)
        except Exception:
            pass
        print(json.dumps(failure), flush=True)
        raise SystemExit(1) from None
    print(json.dumps({"completed": report["completed"], "indexed_pages": len(report["pages"]),
                      "queries": len(report["queries"]), "metrics_evaluated": False}), flush=True)


if __name__ == "__main__":
    main()
