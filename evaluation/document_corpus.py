"""Prepare bounded visual PDF subsets and score original-page rankings offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4

import pymupdf

MAX_PDF_BYTES = 52_428_800
MAX_PART_PAGES = 100
MAX_CORPUS_PAGES = 300
MAX_QUESTIONS = 40
EVIDENCE_LIMIT = 3
ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, code: str) -> None:
    if not condition:
        raise ValueError(code)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bounded(path: Path, limit: int) -> bytes:
    require(not path.is_symlink() and path.is_file(), "missing_or_unsafe_input")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit, "invalid_input_size")
    return data


def parse_json(data: bytes):
    def unique(pairs):
        result = {}
        for name, value in pairs:
            require(name not in result, "duplicate_json_key")
            result[name] = value
        return result

    def invalid_constant(_value):
        raise ValueError("invalid_json_number")

    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid_constant)


def read_json(path: Path, limit: int = 2_000_000):
    return parse_json(bounded(path, limit))


def write_json(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def is_sha(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def page_signature(page) -> tuple[int, int, str]:
    width, height = (math.ceil(length * 200 / 72) for length in (page.rect.width, page.rect.height))
    require(width > 0 and height > 0 and width * height <= 25_000_000, "mapping_render_pixel_limit")
    raster = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)
    return raster.width, raster.height, sha(raster.samples)


def split_pdf(original: Path, destination: Path, part_sizes: list[int]) -> dict:
    """Verify each copied page visually and preserve its position in the original."""
    raw = bounded(original, MAX_PDF_BYTES)
    require(raw.startswith(b"%PDF-"), "invalid_original_pdf")
    require(bool(part_sizes) and all(type(n) is int and 1 <= n <= MAX_PART_PAGES for n in part_sizes),
            "subset_page_limit")
    with pymupdf.open(stream=raw, filetype="pdf") as source:
        require(source.is_pdf and not source.needs_pass and source.page_count == sum(part_sizes)
                and source.page_count <= MAX_CORPUS_PAGES, "original_pdf_coverage_mismatch")
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        manifest = {"schema_version": 1, "original_sha256": sha(raw), "page_count": source.page_count, "parts": []}
        first = 1
        for index, count in enumerate(part_sizes, 1):
            part_id = f"part-{index:02d}"
            filename = f"{part_id}.pdf"
            last = first + count - 1
            with pymupdf.open(stream=raw, filetype="pdf") as subset:
                # Select on a copy so inheritable page attributes continue to render identically.
                subset.select(list(range(first - 1, last)))
                payload = subset.tobytes(garbage=4, deflate=True)
            require(len(payload) <= MAX_PDF_BYTES, "subset_byte_limit")
            with pymupdf.open(stream=payload, filetype="pdf") as checked:
                require(checked.page_count == count, "subset_page_count_mismatch")
                require(all(page_signature(checked[i]) == page_signature(source[first - 1 + i]) for i in range(count)),
                        "subset_visual_mapping_mismatch")
            with (destination / filename).open("xb") as stream:
                stream.write(payload)
            manifest["parts"].append({"id": part_id, "filename": filename, "sha256": sha(payload),
                                      "original_first": first, "original_last": last, "page_count": count})
            first = last + 1
    write_json(destination / "corpus.json", manifest)
    return manifest


def page_map(manifest: dict) -> dict[int, tuple[str, int]]:
    require(isinstance(manifest, dict) and set(manifest) == {"schema_version", "original_sha256", "page_count", "parts"}
            and type(manifest["schema_version"]) is int and manifest["schema_version"] == 1
            and is_sha(manifest["original_sha256"])
            and type(manifest["page_count"]) is int and 1 <= manifest["page_count"] <= MAX_CORPUS_PAGES
            and isinstance(manifest["parts"], list) and 1 <= len(manifest["parts"]) <= MAX_CORPUS_PAGES,
            "invalid_corpus_manifest")
    result = {}
    for index, part in enumerate(manifest["parts"], 1):
        part_id = f"part-{index:02d}"
        first = len(result) + 1
        require(isinstance(part, dict) and set(part) == {"id", "filename", "sha256", "original_first", "original_last", "page_count"}
                and part["id"] == part_id and part["filename"] == f"{part_id}.pdf" and is_sha(part["sha256"])
                and all(type(part[k]) is int for k in ("original_first", "original_last", "page_count"))
                and part["original_first"] == first and 1 <= part["page_count"] <= MAX_PART_PAGES
                and part["original_last"] == first + part["page_count"] - 1 <= manifest["page_count"],
                "invalid_corpus_page_map")
        for offset in range(part["page_count"]):
            result[first + offset] = (part_id, offset + 1)
    require(len(result) == manifest["page_count"], "incomplete_corpus_page_map")
    return result


def validate_questions(questions: list[dict]) -> None:
    require(isinstance(questions, list) and 1 <= len(questions) <= MAX_QUESTIONS, "invalid_corpus_questions")
    ids = set()
    for item in questions:
        require(isinstance(item, dict) and set(item) == {"id", "query"}
                and isinstance(item["id"], str) and re.fullmatch(r"q[0-9]{3}", item["id"]) is not None
                and item["id"] not in ids and isinstance(item["query"], str) and 1 <= len(item["query"].strip()) <= 1500,
                "invalid_corpus_question_or_embedded_labels")
        ids.add(item["id"])


def validate_references(references: dict, manifest: dict, questions: list[dict]) -> None:
    require(isinstance(references, dict) and set(references) == {"original_sha256", "references"}
            and references["original_sha256"] == manifest["original_sha256"]
            and isinstance(references["references"], dict)
            and references["references"].keys() == {item["id"] for item in questions}, "reference_corpus_mismatch")
    for ref in references["references"].values():
        require(isinstance(ref, dict) and set(ref) == {"split", "category", "groups", "criteria"}
                and ref["split"] in ("development", "held_out") and isinstance(ref["category"], str)
                and bool(ref["category"].strip())
                and isinstance(ref["criteria"], list) and bool(ref["criteria"])
                and all(isinstance(rule, str) and bool(rule.strip()) for rule in ref["criteria"])
                and isinstance(ref["groups"], list) and len(ref["groups"]) <= EVIDENCE_LIMIT, "invalid_reference")
        seen = set()
        for group in ref["groups"]:
            require(isinstance(group, list) and bool(group) and all(type(number) is int
                    and 1 <= number <= manifest["page_count"] for number in group), "invalid_reference_pages")
            require(len(group) == len(set(group)) and not seen.intersection(group), "overlapping_reference_pages")
            seen.update(group)


def validated_rankings(report: dict, manifest: dict, questions: list[dict]) -> dict[str, list[dict]]:
    mapping = page_map(manifest)
    validate_questions(questions)
    require(report["completed"] is True and report["corpus"] == manifest
            and [row["id"] for row in report["queries"]] == [item["id"] for item in questions],
            "ranking_corpus_or_question_mismatch")
    result = {}
    for question, query in zip(questions, report["queries"], strict=True):
        hits = query["hits"]
        require(query["query"] == question["query"] and len(hits) == min(len(mapping), 5),
                "incomplete_or_changed_ranking")
        seen = set()
        last = None
        for rank, hit in enumerate(hits, 1):
            number, score = hit["original_page"], hit["score"]
            require(type(number) is int and number in mapping and number not in seen
                    and type(hit["local_page"]) is int and (hit["part"], hit["local_page"]) == mapping[number]
                    and type(hit["rank"]) is int and hit["rank"] == rank and type(score) in (int, float)
                    and math.isfinite(score) and -1 <= score <= 1, "invalid_ranked_page")
            ordered = (-score, number)
            require(last is None or last <= ordered, "invalid_global_rank_order")
            last = ordered
            seen.add(number)
        result[question["id"]] = hits
    return result


def score_retrieval(report: dict, manifest: dict, questions: list[dict], references: dict) -> dict:
    rankings = validated_rankings(report, manifest, questions)
    validate_references(references, manifest, questions)
    rows = []
    for identifier, hits in rankings.items():
        ref = references["references"][identifier]
        groups = [set(group) for group in ref["groups"]]
        found = [hit["original_page"] for hit in hits]
        metrics = {}
        for k in (1, 3, 5):
            coverage = [bool(group.intersection(found[:k])) for group in groups]
            metrics.update({
                f"hit_at_{k}": any(coverage) if groups else None,
                f"all_support_at_{k}": all(coverage) if groups else None,
                f"support_recall_at_{k}": sum(coverage) / len(groups) if groups else None,
            })
        rows.append({"id": identifier, "split": ref["split"], "category": ref["category"], **metrics})
    summary = {}
    for split in ("overall", "development", "held_out"):
        eligible = [row for row in rows if split == "overall" or row["split"] == split]
        scored = [row for row in eligible if row["hit_at_1"] is not None]
        summary[split] = {"answerable": len(scored), "unanswerable": len(eligible) - len(scored),
                          **{key: sum(row[key] for row in scored) / len(scored) if scored else None
                             for key in rows[0] if "_at_" in key}}
    return {"retrieval_only": True, "summary": summary, "queries": rows}


def oracle_selection(report: dict, manifest: dict, questions: list[dict], references: dict) -> dict[str, list[int]]:
    """Select one pre-labelled page per missing support group after baseline search."""
    rankings = validated_rankings(report, manifest, questions)
    validate_references(references, manifest, questions)
    result = {}
    for identifier, hits in rankings.items():
        pages = [hit["original_page"] for hit in hits[:EVIDENCE_LIMIT]]
        groups = references["references"][identifier]["groups"]
        if any(not set(group).intersection(pages) for group in groups):
            result[identifier] = [group[0] for group in groups]
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    split = modes.add_parser("split")
    split.add_argument("--pdf", type=Path, required=True)
    split.add_argument("--part-sizes", type=int, nargs="+", required=True)
    split.add_argument("--destination", type=Path, required=True)
    for name in ("score", "oracle"):
        command = modes.add_parser(name)
        for flag in ("manifest", "questions", "references", "rankings", "destination"):
            command.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    private = (ROOT / ".local/evaluation").resolve()
    try:
        destination = args.destination.resolve()
        require(not args.destination.is_symlink() and destination.is_relative_to(private), "private_destination_required")
        if args.mode == "split":
            destination = destination / str(uuid4())
            manifest = split_pdf(args.pdf, destination, args.part_sizes)
            print(json.dumps({"directory": str(destination), "parts": len(manifest["parts"]), "pages": manifest["page_count"]}))
            return
        manifest = read_json(args.manifest)
        questions = read_json(args.questions)
        references = read_json(args.references)
        ranking_bytes = bounded(args.rankings, 2_000_000)
        report = parse_json(ranking_bytes)
        if args.mode == "score":
            result = score_retrieval(report, manifest, questions, references)
        else:
            result = {"ranking_sha256": sha(ranking_bytes),
                      "selection": oracle_selection(report, manifest, questions, references)}
        write_json(destination, result)
        print(json.dumps({"completed": True, "mode": args.mode}))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        print('{"completed":false,"code":"corpus_preparation_or_validation_failed"}')
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
