"""Verify and preserve private Colab generation evidence; never publish application state."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "notebooks"), str(ROOT / "services/ai/src")]
import colab_vlm as experiment
from pixelrag_ai.vlm import SYSTEM_PROMPT_HISTORY, SYSTEM_PROMPT_SHA256, SYSTEM_PROMPT_V1, SYSTEM_PROMPT_VERSION

evidence = experiment.evidence_module()
EvidenceError = evidence.EvidenceError
require = evidence.require
MEMORY_KEYS = {"free_gib", "total_gib", "allocated_gib", "reserved_gib",
               "peak_allocated_gib", "peak_reserved_gib"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def finite(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def memory(value: dict) -> None:
    require(isinstance(value, dict) and set(value) == MEMORY_KEYS, "invalid_gpu_memory_fields")
    require(all(finite(number) for number in value.values()), "invalid_gpu_memory_number")
    require(value["total_gib"] > 0 and value["free_gib"] <= value["total_gib"]
            and value["allocated_gib"] <= value["reserved_gib"] <= value["total_gib"]
            and value["allocated_gib"] <= value["peak_allocated_gib"] <= value["peak_reserved_gib"]
            and value["reserved_gib"] <= value["peak_reserved_gib"] <= value["total_gib"],
            "inconsistent_gpu_memory")
    require(value["free_gib"] + value["reserved_gib"] <= value["total_gib"] + 0.001,
            "inconsistent_gpu_memory")


def dependency_policy(report: dict) -> dict:
    legacy = report["profile"] == experiment.LEGACY_PROFILE
    if legacy:
        require("dependency_profile" not in report, "historical_dependency_profile_changed")
        profile = experiment.LEGACY_DEPENDENCY_PROFILE
    else:
        recorded = report["dependency_profile"]
        require(isinstance(recorded, dict), "generation_dependency_profile_mismatch")
        profile = recorded.get("id")
        require(profile in (experiment.DEPENDENCY_PROFILE, experiment.CANDIDATE_DEPENDENCY_PROFILE),
                "generation_dependency_profile_mismatch")
        require(evidence.canonical(recorded) ==
                evidence.canonical(experiment.dependency_identity(profile)),
                "generation_dependency_profile_mismatch")
    versions = experiment.dependency_versions(profile)
    require(report["packages"] == {name: versions[name.lower()] for name in
            ("transformers", "huggingface-hub", "safetensors", "Pillow")}, "generation_packages_mismatch")
    return {**experiment.dependency_identity(profile),
            "basis": "inferred_from_archived_lock" if legacy else "recorded_in_report"}


def verify_crop_png(path: Path, expected: dict, reported: dict) -> None:
    """Prove the reported PNG bytes decode to the independently derived RGB crop."""
    data = evidence.read_bounded(path, 52_428_800)
    require(sha(data) == reported.get("input_image_sha256"), "generation_crop_png_checksum_mismatch")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            require(image.size == (expected["input_width"], expected["input_height"])
                    and image.mode == "RGB" and image.n_frames == 1, "generation_crop_png_format_mismatch")
            require(sha(image.tobytes()) == expected["input_pixels_sha256"], "generation_crop_png_pixels_mismatch")
    except (OSError, Image.DecompressionBombError):
        raise EvidenceError("generation_crop_png_format_mismatch") from None


def validate_stage(stage: dict, total_gib: float) -> None:
    require(finite(stage["wall_seconds"]) and stage["wall_seconds"] > 0, "invalid_generation_timing")
    for point in ("memory_before", "memory_after"):
        memory(stage[point])
        require(stage[point]["total_gib"] == total_gib, "gpu_device_memory_changed")


def validate_tokens(tokens: dict, max_pixels: int) -> None:
    require(type(tokens["input_tokens"]) is int and 0 < tokens["input_tokens"] <= 4096
            and type(tokens["generated_tokens"]) is int
            and 0 < tokens["generated_tokens"] <= tokens["max_new_tokens"]
            and type(tokens["max_new_tokens"]) is int and tokens["max_new_tokens"] == experiment.MAX_NEW_TOKENS
            and tokens["eos_reached"] is True, "invalid_generation_tokens_or_stop")
    grid = tokens["image_grid_thw"]
    require(isinstance(grid, list) and len(grid) == 3
            and all(type(value) is int and value > 0 for value in grid)
            and grid[0] == 1 and grid[1] % 2 == grid[2] % 2 == 0, "invalid_generation_image_grid")
    area = math.prod(grid) * 16 * 16
    require(type(tokens["processed_image_pixels"]) is int and tokens["processed_image_pixels"] == area
            and type(tokens["max_image_pixels"]) is int
            and tokens["max_image_pixels"] == max_pixels and area <= max_pixels,
            "invalid_generation_image_budget")


def verify_recovery_attempts(report: dict, source: dict, max_pixels: int, total_gib: float) -> list[dict]:
    attempts = report["generation_attempts"]
    require(isinstance(attempts, list) and 1 <= len(attempts) <= 2, "invalid_generation_attempt_count")
    for index, attempt in enumerate(attempts):
        require(isinstance(attempt, dict)
                and set(attempt) == {"prompt", "raw_output", "token_usage", "generation", "validation_code"}
                and attempt["prompt"] == experiment.experiment_prompt(experiment.TREE_RECOVERY_VARIANT, retry=bool(index))[0],
                "invalid_generation_attempt_prompt")
        validate_stage(attempt["generation"], total_gib)
        validate_tokens(attempt["token_usage"], max_pixels)
        require(attempt["token_usage"]["image_grid_thw"] == report["token_usage"]["image_grid_thw"]
                and isinstance(attempt["raw_output"], str) and len(attempt["raw_output"]) <= 16000,
                "invalid_generation_attempt_output")
        if index == len(attempts) - 1:
            require(attempt["validation_code"] is None and all(evidence.canonical(attempt[key]) == evidence.canonical(report[key])
                    for key in ("raw_output", "token_usage", "generation")), "generation_final_attempt_mismatch")
        else:
            try:
                experiment.validate_tree_observation(attempt["raw_output"], source, True)
            except experiment.ProbeError as error:
                require(str(error) in experiment.TREE_FORMAT_RETRY_ERRORS and attempt["validation_code"] == str(error),
                        "generation_retry_not_permitted")
            else:
                raise EvidenceError("generation_retry_not_permitted")
    return attempts


def verify(data: bytes, inputs: Path, pages: Path, pdf: Path, *, crop_png: Path | None = None) -> dict:
    report = evidence.parse(data)
    _, source = experiment.select_source(inputs, pages)
    pdf_bytes = evidence.read_bounded(pdf, 52_428_800)
    require(pdf_bytes.startswith(b"%PDF-") and sha(pdf_bytes) == source["pdf_sha256"], "source_pdf_checksum_mismatch")
    try:
        require(type(report["schema_version"]) is int and report["schema_version"] == 1,
                "generation_schema_mismatch")
        require(report["profile"] in (experiment.LEGACY_PROFILE, experiment.PROFILE) and report["completed"] is True
                and report["output_contract_valid"] is True, "incomplete_generation")
        dependencies = dependency_policy(report)
        for flag in ("production_pipeline_verified", "hosted_vlm_verified", "clickable_citations_verified",
                     "production_configuration_changed"):
            require(report[flag] is False, "invalid_experiment_scope")
        require(report["human_grounding_review"] == "pending", "raw_review_status_changed")
        require(evidence.canonical(report["source"]) == evidence.canonical(source), "generation_source_mismatch")
        model = experiment.pin()
        require(report["model_id"] == model["model_id"] and report["model_revision"] == model["revision"]
                and report["snapshot"]["revision"] == model["revision"]
                and type(report["snapshot"]["verified_files"]) is int
                and report["snapshot"]["verified_files"] == len(model["files"]), "generation_model_pin_mismatch")
        # The first export hashed CRLF bytes on Windows. Check exact LF/CRLF byte
        # representations of the same reviewed manifest, never arbitrary reformatted JSON.
        manifest = (ROOT / "notebooks/vlm-model-pin.json").read_bytes().replace(b"\r\n", b"\n")
        variants = {sha(manifest): "LF", sha(manifest.replace(b"\n", b"\r\n")): "CRLF"}
        require(report["model_pin_sha256"] in variants, "generation_manifest_hash_mismatch")
        require(report["selected_dtype"] == "float16" and report["attention"] == "sdpa", "generation_precision_mismatch")
        require(report.get("semantic_correctness_verified", False) is False
                and report.get("assistant_grounding_review", "pending") == "pending", "invalid_semantic_review_scope")
        old_sha = sha(SYSTEM_PROMPT_V1.encode())
        variant = report.get("generation_variant")
        tree_observation = isinstance(variant, str) and variant in experiment.TREE_PROMPTS
        if "prompt" in report:
            prompt = report["prompt"]
            known_prompts = dict(SYSTEM_PROMPT_HISTORY)
            for tree_variant in experiment.TREE_PROMPTS:
                identity, _ = experiment.experiment_prompt(tree_variant)
                known_prompts[identity["version"]] = identity["sha256"]
            require(isinstance(prompt, dict) and set(prompt) == {"version", "sha256"}
                    and isinstance(prompt["version"], str)
                    and prompt["version"] in known_prompts
                    and known_prompts[prompt["version"]] == prompt["sha256"],
                    "generation_prompt_mismatch")
            attribution = {**prompt, "basis": "recorded_in_report"}
        else:
            require(report["profile"] == experiment.LEGACY_PROFILE, "generation_prompt_missing")
            attribution = {"version": "visual-grounding-v1", "sha256": old_sha,
                           "basis": "inferred_from_451338c_not_recorded_in_report"}
        if report["profile"] == experiment.PROFILE:
            expected_prompt = experiment.experiment_prompt(variant)[0]["version"] if tree_observation else SYSTEM_PROMPT_VERSION
            require(attribution["version"] == expected_prompt, "generation_prompt_profile_mismatch")
        else:
            require(not tree_observation and attribution["version"] in SYSTEM_PROMPT_HISTORY,
                    "generation_prompt_profile_mismatch")
        max_pixels = experiment.MAX_PIXELS
        image_input = None
        crop_png_verified = False
        if attribution["version"] == SYSTEM_PROMPT_VERSION or tree_observation:
            variant = report["generation_variant"]
            require(variant in experiment.GENERATION_VARIANTS, "generation_variant_mismatch")
            require(report["semantic_correctness_verified"] is False
                    and report["assistant_grounding_review"] == "pending", "invalid_semantic_review_scope")
            image_input = report["image_input"]
            source_path = pages / Path(source["image"]["path"]).name
            crop = experiment.GENERATION_VARIANTS[variant]["mode"] == "manual_crop"
            legacy = report["profile"] == experiment.LEGACY_PROFILE
            if crop:
                if legacy or crop_png is None:
                    require(report["packages"]["Pillow"] == experiment.PILLOW_VERSION,
                            "generation_crop_encoder_unavailable")
                if legacy:
                    require(not {"encoder", "input_pixels_sha256", "input_pixels_format"} & image_input.keys(),
                            "historical_crop_metadata_changed")
            prepared, expected = experiment.prepare_image(source_path, source, variant, image_input.get("bbox"))
            prepared.close()
            if crop and legacy:
                for key in ("encoder", "input_pixels_sha256", "input_pixels_format"):
                    expected.pop(key)
            if crop and not legacy:
                encoder = image_input.get("encoder")
                if crop_png is not None:
                    require(isinstance(encoder, dict) and set(encoder) == set(expected["encoder"])
                            and encoder["format"] == expected["encoder"]["format"]
                            and encoder["Pillow"] == report["packages"]["Pillow"]
                            and isinstance(encoder["zlib"], str)
                            and re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){1,3}(?:\.zlib-ng)?", encoder["zlib"]),
                            "generation_crop_encoder_unavailable")
                    verify_crop_png(crop_png, expected, image_input)
                    expected.update(encoder=encoder, input_image_sha256=image_input["input_image_sha256"])
                    crop_png_verified = True
                else:
                    require(evidence.canonical(encoder) == evidence.canonical(expected["encoder"]),
                            "generation_crop_encoder_unavailable")
            require(evidence.canonical(image_input) == evidence.canonical(expected), "generation_image_input_mismatch")
            max_pixels = experiment.GENERATION_VARIANTS[variant]["max_pixels"]
        else:
            require("generation_variant" not in report and "image_input" not in report,
                    "unexpected_historical_generation_variant")
        require(crop_png is None or crop_png_verified, "unexpected_generation_crop_png")
        runtime = report["runtime"]
        if dependencies["id"] == experiment.CANDIDATE_DEPENDENCY_PROFILE:
            candidate = experiment.dependency_versions(dependencies["id"])
            gpu_versions = (candidate["torch"], candidate["torchvision"])
        else:
            gpu_versions = ("2.11.0+cu130", "0.26.0+cu130")
        require(runtime["profile"] == "colab-t4-fp16-v1"
                and re.fullmatch(r"3\.13\.\d+", runtime["python"]) is not None
                and (runtime["torch"], runtime["torchvision"]) == gpu_versions
                and runtime["cuda"] == "13.0" and runtime["gpu"] in ("Tesla T4", "NVIDIA Tesla T4")
                and runtime["compute_capability"] == [7, 5] and runtime["selected_dtype"] == "float16"
                and runtime["native_bf16_tensor_cores"] is False
                and runtime["production_python_312_profile_validated"] is False,
                "generation_runtime_mismatch")
        require(type(runtime["minimum_free_gib"]) in (int, float)
                and runtime["minimum_free_gib"] == 10.0, "generation_memory_preflight_mismatch")
        memory(runtime["memory"])
        require(runtime["memory"]["free_gib"] >= runtime["minimum_free_gib"], "generation_memory_preflight_failed")
        total_gib = runtime["memory"]["total_gib"]
        for name in ("model_load", "generation"):
            validate_stage(report[name], total_gib)
        require(report["model_load"]["memory_before"]["free_gib"] >= runtime["minimum_free_gib"],
                "generation_memory_preflight_failed")
        tokens = report["token_usage"]
        validate_tokens(tokens, max_pixels)
        require(isinstance(report["raw_output"], str) and len(report["raw_output"]) <= 16000,
                "invalid_generation_output")
        assessment = None
        attempts = []
        if variant == experiment.TREE_RECOVERY_VARIANT:
            attempts = verify_recovery_attempts(report, source, max_pixels, total_gib)
        else:
            require("generation_attempts" not in report, "unexpected_generation_attempts")
        if tree_observation:
            answer, assessment = experiment.validate_tree_observation(report["raw_output"], source, True)
            require(evidence.canonical(assessment) == evidence.canonical(report["rotation_consistency"]),
                    "generation_rotation_consistency_changed")
        else:
            require("rotation_consistency" not in report, "unexpected_generation_rotation_consistency")
            answer = experiment.validate_answer(report["raw_output"], source, True).model_dump(mode="json")
        require(evidence.canonical(answer) == evidence.canonical(report["answer"]),
                "generation_answer_changed")
    except EvidenceError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, experiment.ProbeError):
        raise EvidenceError("invalid_generation_report_structure") from None
    stages = [attempt["generation"] for attempt in attempts] if attempts else [report["generation"]]
    memory_stages = [report["model_load"], *stages]
    return {
        "generation_report_sha256": sha(data), "generation_report_consistent": True,
        "dependency_profile": dependencies,
        "source_pdf_and_image_verified_locally": True,
        "execution_provenance": "local report consistency and source checks only",
        "inference_executed_by_importer": False, "snapshot_bytes_verified_locally": False,
        "model_manifest_byte_variant": variants[report["model_pin_sha256"]], "prompt_attribution": attribution,
        "production_pipeline_verified": False, "hosted_vlm_verified": False,
        "clickable_citations_verified": False, "human_grounding_review": "pending",
        "semantic_correctness_verified": False, "assistant_grounding_review": "requires_independent_review",
        "image_input": image_input,
        **({"crop_png_bytes_and_pixels_verified": True} if crop_png_verified else {}),
        **({"rotation_consistency_status": assessment["status"]} if assessment is not None else {}),
        **({"generation_attempt_count": len(attempts),
            "total_generated_tokens": sum(attempt["token_usage"]["generated_tokens"] for attempt in attempts)}
           if attempts else {}),
        "summary": {"model_id": report["model_id"], "model_revision": report["model_revision"],
                    "precision": report["selected_dtype"], "page_number": source["page_number"],
                    "row": source["row"], "citation_scope": source["citation_scope"],
                    "answer_contract_valid": True, "model_load_seconds": report["model_load"]["wall_seconds"],
                    "generation_seconds": (round(sum(stage["wall_seconds"] for stage in stages), 6)
                                           if attempts else report["generation"]["wall_seconds"]),
                    "generated_tokens": tokens["generated_tokens"],
                    "peak_allocated_gpu_gib": max(stage["memory_after"]["peak_allocated_gib"] for stage in memory_stages),
                    "peak_reserved_gpu_gib": max(stage["memory_after"]["peak_reserved_gib"] for stage in memory_stages)},
    }


def import_report(path: Path, inputs: Path, pages: Path, pdf: Path, destination: Path,
                  *, crop_png: Path | None = None) -> dict:
    private = (ROOT / ".local/evaluation").resolve()
    require(destination.resolve().is_relative_to(private), "destination_must_be_private_local_evaluation")
    data = evidence.read_bounded(path, 5_000_000)
    receipt = verify(data, inputs, pages, pdf, crop_png=crop_png)
    target = destination / receipt["generation_report_sha256"]
    require(not target.is_symlink() and target.resolve().is_relative_to(private), "unsafe_generation_destination")
    receipt_bytes = (json.dumps(receipt, indent=2, allow_nan=False) + "\n").encode()
    receipt_name = "verification.json"
    previous = target / receipt_name
    require(not previous.is_symlink(), "unsafe_generation_destination")
    if previous.exists() and evidence.read_bounded(previous, 5_000_000) != receipt_bytes:
        # Verifier improvements append a new receipt; raw output and old receipts stay immutable.
        # Short filename also fits Windows MAX_PATH in ordinary checkout/temp roots.
        # Existing bytes are still compared in full, so a prefix collision cannot overwrite evidence.
        receipt_name = f"verification-{sha(receipt_bytes)[:16]}.json"
    payloads = {"generation.json": data, receipt_name: receipt_bytes}
    for name, value in payloads.items():
        output = target / name
        require(not output.is_symlink(), "unsafe_generation_destination")
        require(not output.exists() or evidence.read_bounded(output, 5_000_000) == value,
                "refusing_to_overwrite_generation_evidence")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, value in payloads.items():
        output = target / name
        if not output.exists():
            with output.open("xb") as stream:
                stream.write(value)
    return {**receipt, "private_directory": str(target.resolve()), "verification_receipt": receipt_name}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    base = ROOT / ".local/evaluation/colab"
    parser.add_argument("--generation", type=Path, required=True)
    parser.add_argument("--crop-png", type=Path, help="Exact crop PNG for verification with a different PNG encoder")
    parser.add_argument("--inputs", type=Path, default=base)
    parser.add_argument("--pages", type=Path, default=base / "pdf-preflight/pages")
    parser.add_argument("--pdf", type=Path, default=ROOT.with_name(ROOT.name + ".local") / "evaluation/colab/advanced-trees.pdf")
    parser.add_argument("--destination", type=Path, default=base / "vlm")
    args = parser.parse_args()
    try:
        receipt = import_report(args.generation, args.inputs, args.pages, args.pdf, args.destination,
                                crop_png=args.crop_png)
    except (EvidenceError, OSError, experiment.ProbeError) as exc:
        code = str(exc) if isinstance(exc, (EvidenceError, experiment.ProbeError)) else "generation_file_io_failed"
        print(json.dumps({"verified": False, "code": code, "inference_executed_by_importer": False}))
        raise SystemExit(1) from None
    print(json.dumps({"verified": True, "summary": receipt["summary"],
                      "private_directory": receipt["private_directory"],
                      "human_grounding_review": "pending", "semantic_correctness_verified": False,
                      "production_pipeline_verified": False}, indent=2))


if __name__ == "__main__":
    main()
