"""CPU evidence-import tests; all generated answers/measurements here are synthetic."""
import copy
import json
from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest

from test_colab_vlm import inputs, load_script

generation = load_script("import-colab-generation")
experiment = generation.experiment


def encoded(value):
    return (json.dumps(value, indent=2) + "\n").encode()


@pytest.fixture
def example(inputs, tmp_path):
    _, source = experiment.select_source(inputs)
    pdf = tmp_path / "original.pdf"
    pdf.write_bytes(b"%PDF-synthetic identity only")
    current = {"free_gib": 10.0, "total_gib": 14.5, "allocated_gib": 4.0,
               "reserved_gib": 4.2, "peak_allocated_gib": 4.1, "peak_reserved_gib": 4.2}
    stage = {"wall_seconds": 1.0, "memory_before": dict(current), "memory_after": dict(current)}
    raw = json.dumps({"content": "Synthetic evidence-parser fixture, never a model answer.",
                      "answer_status": "grounded", "citation_ids": [source["citation_id"]]})
    report = {
        "schema_version": 1, "profile": experiment.LEGACY_PROFILE, "completed": True,
        "production_pipeline_verified": False, "hosted_vlm_verified": False,
        "clickable_citations_verified": False, "production_configuration_changed": False,
        "human_grounding_review": "pending", "source": source,
        "model_id": experiment.pin()["model_id"], "model_revision": experiment.pin()["revision"],
        "snapshot": {"revision": experiment.pin()["revision"], "verified_files": 11},
        "model_pin_sha256": experiment.digest(experiment.ROOT / "notebooks/vlm-model-pin.json"),
        "selected_dtype": "float16", "attention": "sdpa",
        "packages": {"transformers": "4.57.1", "huggingface-hub": "0.36.2",
                     "safetensors": "0.8.0", "Pillow": "11.2.1"},
        "runtime": {"profile": "colab-t4-fp16-v1", "python": "3.13.16", "torch": "2.11.0+cu130",
                    "torchvision": "0.26.0+cu130", "cuda": "13.0", "gpu": "Tesla T4",
                    "compute_capability": [7, 5], "selected_dtype": "float16",
                    "native_bf16_tensor_cores": False, "production_python_312_profile_validated": False,
                    "minimum_free_gib": 10.0, "memory": dict(current)},
        "model_load": copy.deepcopy(stage), "generation": copy.deepcopy(stage),
        "token_usage": {"input_tokens": 900, "generated_tokens": 100, "max_new_tokens": 512,
                        "eos_reached": True, "image_grid_thw": [1, 32, 32],
                        "processed_image_pixels": 262144, "max_image_pixels": 1048576},
        "raw_output": raw,
        "answer": experiment.validate_answer(raw, source, True).model_dump(mode="json"),
        "output_contract_valid": True,
    }
    return report, pdf


def verify(report, pdf, inputs, **options):
    return generation.verify(encoded(report), inputs, inputs / "pages", pdf, **options)


def test_consistent_report_is_bound_to_actual_ranking_and_does_not_upgrade_scope(inputs, example):
    report, pdf = example
    receipt = verify(report, pdf, inputs)
    assert receipt["summary"]["page_number"] == 12  # Source fixture's real top-one; not LL label 7.
    assert receipt["summary"]["answer_contract_valid"] is True
    assert receipt["source_pdf_and_image_verified_locally"] is True
    assert receipt["snapshot_bytes_verified_locally"] is False
    assert receipt["production_pipeline_verified"] is False
    assert receipt["inference_executed_by_importer"] is False
    assert receipt["execution_provenance"] == "local report consistency and source checks only"
    assert receipt["human_grounding_review"] == "pending"
    assert receipt["prompt_attribution"]["basis"].startswith("inferred_from_451338c")


@pytest.mark.parametrize("case", [
    "model", "snapshot", "manifest", "embedding", "pdf", "image", "page", "row", "rank", "score",
    "citation_scope", "citation_id", "answer", "raw_unknown_citation", "production", "hosted", "clicked",
    "configuration", "human_review", "timing_negative", "timing_boolean", "memory_negative", "memory_peak",
    "memory_total", "low_memory", "dtype", "torch", "python", "packages", "tokens_boolean", "tokens_limit",
    "tokens_zero", "truncation", "grid_boolean", "grid_video", "grid_odd", "grid_area", "image_limit", "prompt",
])
def test_tampered_metadata_or_answer_fails_without_import(inputs, example, case):
    report, pdf = example
    if case == "model": report["model_revision"] = "0" * 40
    elif case == "snapshot": report["snapshot"]["verified_files"] = True
    elif case == "manifest": report["model_pin_sha256"] = "0" * 64
    elif case == "embedding": report["source"]["embedding_model_revision"] = "0" * 40
    elif case == "pdf": report["source"]["pdf_sha256"] = "0" * 64
    elif case == "image": report["source"]["image"]["sha256"] = "0" * 64
    elif case in ("page", "row", "rank", "score"):
        key = {"page": "page_number", "row": "row", "rank": "rank", "score": "score"}[case]
        report["source"][key] = 7
    elif case in ("citation_scope", "citation_id"): report["source"][case] = "invented-experiment-authority"
    elif case == "answer": report["answer"]["content"] = "manually replaced answer"
    elif case == "raw_unknown_citation":
        value = json.loads(report["raw_output"])
        value["citation_ids"] = ["11111111-1111-4111-8111-111111111111"]
        report["raw_output"] = json.dumps(value)
    elif case in ("production", "hosted", "clicked", "configuration"):
        key = {"production": "production_pipeline_verified", "hosted": "hosted_vlm_verified",
               "clicked": "clickable_citations_verified", "configuration": "production_configuration_changed"}[case]
        report[key] = True
    elif case == "human_review": report["human_grounding_review"] = "passed"
    elif case == "timing_negative": report["generation"]["wall_seconds"] = -1
    elif case == "timing_boolean": report["generation"]["wall_seconds"] = True
    elif case == "memory_negative": report["generation"]["memory_after"]["free_gib"] = -1
    elif case == "memory_peak": report["generation"]["memory_after"]["peak_allocated_gib"] = 2
    elif case == "memory_total": report["generation"]["memory_after"]["total_gib"] = 16
    elif case == "low_memory": report["model_load"]["memory_before"]["free_gib"] = 9
    elif case == "dtype": report["selected_dtype"] = "bfloat16"
    elif case in ("torch", "python"): report["runtime"][case] = "changed"
    elif case == "packages": report["packages"]["transformers"] = "unreviewed"
    elif case == "tokens_boolean": report["token_usage"]["generated_tokens"] = True
    elif case == "tokens_limit": report["token_usage"]["generated_tokens"] = 513
    elif case == "tokens_zero": report["token_usage"]["generated_tokens"] = 0
    elif case == "truncation": report["token_usage"]["eos_reached"] = False
    elif case == "grid_boolean": report["token_usage"]["image_grid_thw"][0] = True
    elif case == "grid_video": report["token_usage"]["image_grid_thw"][0] = 2
    elif case == "grid_odd": report["token_usage"]["image_grid_thw"][1] = 31
    elif case == "grid_area": report["token_usage"]["processed_image_pixels"] += 1
    elif case == "image_limit": report["token_usage"]["max_image_pixels"] *= 2
    elif case == "prompt": report["prompt"] = {"version": "unreviewed", "sha256": "0" * 64}
    with pytest.raises(generation.EvidenceError):
        verify(report, pdf, inputs)


def test_pdf_bytes_must_match_before_any_private_import(inputs, example):
    report, pdf = example
    pdf.write_bytes(b"%PDF-different content")
    with pytest.raises(generation.EvidenceError, match="source_pdf_checksum_mismatch"):
        verify(report, pdf, inputs)


def test_prompt_metadata_and_line_endings_preserve_historical_manifest_identity(inputs, example):
    report, pdf = example
    report["prompt"] = {"version": "visual-grounding-v2",
                        "sha256": generation.SYSTEM_PROMPT_HISTORY["visual-grounding-v2"]}
    manifest = (generation.ROOT / "notebooks/vlm-model-pin.json").read_bytes().replace(b"\r\n", b"\n")
    for data, variant in [(manifest, "LF"), (manifest.replace(b"\n", b"\r\n"), "CRLF")]:
        report["model_pin_sha256"] = generation.sha(data)
        receipt = verify(report, pdf, inputs)
        assert receipt["model_manifest_byte_variant"] == variant
        assert receipt["prompt_attribution"]["basis"] == "recorded_in_report"


def test_import_preserves_bytes_and_refuses_overwrites_or_public_destinations(inputs, example, tmp_path, monkeypatch):
    report, pdf = example
    source = tmp_path / "download.json"
    data = encoded(report)
    source.write_bytes(data)
    # Only the output policy root changes in this test, never source/model-pin verification.
    fake_root = tmp_path / "checkout"
    monkeypatch.setattr(generation, "ROOT", fake_root)
    monkeypatch.setattr(generation, "verify", lambda *args, **kwargs: {"generation_report_sha256": generation.sha(data)})
    with pytest.raises(generation.EvidenceError, match="private_local_evaluation"):
        generation.import_report(source, inputs, inputs / "pages", pdf, tmp_path / "public")
    destination = fake_root / ".local/evaluation/vlm"
    receipt = generation.import_report(source, inputs, inputs / "pages", pdf, destination)
    saved = Path(receipt["private_directory"]) / "generation.json"
    assert saved.read_bytes() == data
    assert generation.import_report(source, inputs, inputs / "pages", pdf, destination) == receipt
    saved.write_bytes(b"different prior evidence")
    with pytest.raises(generation.EvidenceError, match="refusing_to_overwrite"):
        generation.import_report(source, inputs, inputs / "pages", pdf, destination)
    assert saved.read_bytes() == b"different prior evidence"


def test_bad_private_report_cli_has_safe_errors_and_no_content_leak(tmp_path):
    path = tmp_path / "generation.json"
    path.write_text('{"PRIVATE ANSWER": NaN}')
    result = subprocess.run([sys.executable, str(generation.ROOT / "scripts/import-colab-generation.py"),
                             "--generation", str(path)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 1 and "PRIVATE ANSWER" not in result.stdout + result.stderr
    assert json.loads(result.stdout)["verified"] is False


def v3_report(report, inputs, variant="full-page-1mp-v3"):
    report["profile"] = experiment.PROFILE
    report["dependency_profile"] = experiment.dependency_identity()
    report["packages"] = {name: experiment.dependency_versions()[name.lower()] for name in ("transformers", "huggingface-hub", "safetensors", "Pillow")}
    report["prompt"] = {"version": generation.SYSTEM_PROMPT_VERSION, "sha256": generation.SYSTEM_PROMPT_SHA256}
    report["generation_variant"] = variant
    report["semantic_correctness_verified"] = False
    report["assistant_grounding_review"] = "pending"
    crop = [0.0, 0.0, 0.5, 0.5] if experiment.GENERATION_VARIANTS[variant]["mode"] == "manual_crop" else None
    image = inputs / report["source"]["image"]["path"]
    prepared, report["image_input"] = experiment.prepare_image(image, report["source"], variant, crop)
    prepared.close()
    report["token_usage"]["max_image_pixels"] = experiment.GENERATION_VARIANTS[variant]["max_pixels"]
    return report


@pytest.mark.parametrize("field", ["id", "lock_sha256"])
def test_new_reports_require_exact_reviewed_dependency_identity(inputs, example, field):
    report, pdf = example
    v3_report(report, inputs)
    report["dependency_profile"][field] = "unreviewed"
    with pytest.raises(generation.EvidenceError, match="generation_dependency_profile_mismatch"):
        verify(report, pdf, inputs)


def test_v3_candidate_requires_matching_wheels_and_retains_pending_review(inputs, example):
    report, pdf = example
    v3_report(report, inputs)
    profile = experiment.CANDIDATE_DEPENDENCY_PROFILE
    report["dependency_profile"] = experiment.dependency_identity(profile)
    versions = experiment.dependency_versions(profile)
    with pytest.raises(generation.EvidenceError, match="generation_packages_mismatch"):
        verify(report, pdf, inputs)
    report["packages"] = {name: versions[name.lower()] for name in report["packages"]}
    with pytest.raises(generation.EvidenceError, match="generation_runtime_mismatch"):
        verify(report, pdf, inputs)
    report["runtime"].update(torch=versions["torch"], torchvision=versions["torchvision"])
    receipt = verify(report, pdf, inputs)
    assert receipt["dependency_profile"]["id"] == profile
    assert receipt["semantic_correctness_verified"] is False
    assert receipt["assistant_grounding_review"] == "requires_independent_review"


def test_unrecognized_prompt_with_absent_digest_is_rejected(inputs, example):
    report, pdf = example
    report["prompt"] = {"version": "unknown", "sha256": None}
    with pytest.raises(generation.EvidenceError, match="generation_prompt_mismatch"):
        verify(report, pdf, inputs)


@pytest.mark.parametrize("historical_version", [None, "visual-grounding-v1", "visual-grounding-v2"])
def test_current_profile_cannot_drop_view_provenance_using_historical_prompt(inputs, example, historical_version):
    report, pdf = example
    v3_report(report, inputs)
    del report["generation_variant"], report["image_input"]
    if historical_version is None:
        del report["prompt"]
    else:
        report["prompt"] = {"version": historical_version, "sha256": generation.SYSTEM_PROMPT_HISTORY[historical_version]}
    with pytest.raises(generation.EvidenceError, match="generation_prompt"):
        verify(report, pdf, inputs)


def test_historical_reports_keep_old_packages_and_cannot_be_relabelled(inputs, example):
    report, pdf = example
    assert verify(report, pdf, inputs)["dependency_profile"]["id"] == experiment.LEGACY_DEPENDENCY_PROFILE
    report["dependency_profile"] = experiment.dependency_identity()
    with pytest.raises(generation.EvidenceError, match="historical_dependency_profile_changed"):
        verify(report, pdf, inputs)


def test_old_crop_encoder_cannot_be_verified_under_new_pillow(inputs, example):
    report, pdf = example
    v3_report(report, inputs, "manual-crop-1mp-v3")
    report["profile"] = experiment.LEGACY_PROFILE
    report.pop("dependency_profile")
    report["packages"]["Pillow"] = "11.2.1"
    with pytest.raises(generation.EvidenceError, match="generation_crop_encoder_unavailable"):
        verify(report, pdf, inputs)


def archived_crop_fixture(report, inputs, tmp_path):
    view = report["image_input"]
    if view["mode"] != "manual_crop":
        return None
    source = report["source"]
    prepared, _ = experiment.prepare_image(inputs / source["image"]["path"], source,
                                           report["generation_variant"], view["bbox"])
    archive = tmp_path / "archived-crop.png"
    with prepared:
        prepared.save(archive, format="PNG")
    assert generation.sha(archive.read_bytes()) == view["input_image_sha256"]
    view["encoder"]["Pillow"] = report["packages"]["Pillow"]
    return archive


@pytest.mark.parametrize("case", ["other_encoder", "other_pillow", "bad_sha", "wrong_pixels", "wrong_size",
                                  "wrong_format", "bad_encoder", "bad_pillow"])
def test_cross_platform_crop_requires_exact_png_and_independently_derived_pixels(inputs, example, tmp_path, monkeypatch, case):
    report, pdf = example
    v3_report(report, inputs, "manual-crop-1mp-v3")
    view = report["image_input"]
    view["encoder"]["Pillow"] = report["packages"]["Pillow"]
    view["encoder"]["zlib"] = "0.1.2"
    if case in ("other_pillow", "bad_pillow"):
        monkeypatch.setattr(experiment, "PILLOW_VERSION", "99.1.0")
    crop_png = tmp_path / "alternate-encoder.png"
    prepared, _ = experiment.prepare_image(inputs / report["source"]["image"]["path"], report["source"],
                                           report["generation_variant"], view["bbox"])
    with prepared:
        if case == "wrong_pixels":
            x = prepared.getpixel((0, 0))
            prepared.putpixel((0, 0), (255 - x[0], x[1], x[2]))
        if case == "wrong_size":
            with Image.new("RGB", (1, 1)) as smaller:
                smaller.save(crop_png)
        elif case == "wrong_format":
            prepared.save(crop_png, format="JPEG")
        else:
            prepared.save(crop_png, compress_level=0)
    if case != "bad_sha":
        view["input_image_sha256"] = generation.sha(crop_png.read_bytes())
    if case == "bad_encoder":
        view["encoder"]["format"] = "unreviewed"
    if case == "bad_pillow":
        view["encoder"]["Pillow"] = "99.1.0"
    if case in ("other_encoder", "other_pillow"):
        with pytest.raises(generation.EvidenceError, match="generation_crop_encoder_unavailable"):
            verify(report, pdf, inputs)
        result = verify(report, pdf, inputs, crop_png=crop_png)
        assert result["crop_png_bytes_and_pixels_verified"] is True
        assert result["semantic_correctness_verified"] is False
        assert result["image_input"] == view
    else:
        expected = {"bad_sha": "png_checksum", "wrong_pixels": "png_pixels", "wrong_size": "png_format",
                    "wrong_format": "png_format", "bad_encoder": "encoder_unavailable",
                    "bad_pillow": "encoder_unavailable"}[case]
        with pytest.raises(generation.EvidenceError, match=f"generation_crop_{expected}"):
            verify(report, pdf, inputs, crop_png=crop_png)


def test_full_page_cannot_use_a_crop_png(inputs, example, tmp_path):
    report, pdf = example
    with pytest.raises(generation.EvidenceError, match="unexpected_generation_crop_png"):
        verify(v3_report(report, inputs), pdf, inputs, crop_png=tmp_path / "unused.png")


def observation(source):
    def tree(root, nodes):
        return {"root": root, "nodes": [
            {"label": name, "left": left, "right": right} for name, left, right in nodes
        ]}

    return {"answer_status": "grounded", "citation_ids": [source["citation_id"]], "observation": {
        "caption": "Synthetic figure", "pivot": "H", "direction": "right",
        "before": tree("H", [("H", "D", None), ("D", None, "F"), ("F", None, None)]),
        "after": tree("D", [("D", None, "H"), ("H", "F", None), ("F", None, None)]),
    }}


@pytest.mark.parametrize("case", ["right", "left", "direction_conflict", "pivot_conflict", "unknown",
                                  "topology_mismatch", "cycle", "duplicate_parent", "missing_node",
                                  "foreign_citation", "abstain", "duplicate_key", "no_eos"])
def test_structured_tree_observation_checks_both_directions_and_never_repairs(inputs, case):
    _, source = experiment.select_source(inputs)
    answer = observation(source)
    obs = answer["observation"]
    expected = {"status": "consistent", "implied_direction": "right", "implied_pivot": "H"}
    if case == "left":
        obs["before"], obs["after"] = obs["after"], obs["before"]
        obs.update(direction="left", pivot="D")
        expected.update(implied_direction="left", implied_pivot="D")
    elif case == "direction_conflict":
        obs["direction"] = "left"
        expected["status"] = "direction_conflict"
    elif case == "pivot_conflict":
        obs["pivot"] = "D"
        expected["status"] = "pivot_conflict"
    elif case == "unknown":
        obs["direction"] = "unknown"
        expected["status"] = "direction_unreported"
    elif case == "topology_mismatch":
        obs["after"] = copy.deepcopy(obs["before"])
        expected.update(status="topology_mismatch", implied_direction=None, implied_pivot=None)
    elif case == "cycle":
        obs["before"]["nodes"][-1]["left"] = "H"
    elif case == "duplicate_parent":
        obs["before"]["nodes"][0]["right"] = "F"
    elif case == "missing_node":
        obs["before"]["nodes"].pop()
    elif case == "foreign_citation":
        answer["citation_ids"] = ["unverified-source"]
    elif case == "abstain":
        answer.update(answer_status="insufficient_evidence", citation_ids=[], observation=None)
        expected.update(status="insufficient_evidence", implied_direction=None, implied_pivot=None)
    text = json.dumps(answer)
    if case == "no_eos":
        with pytest.raises(experiment.ProbeError, match="no_eos"):
            experiment.validate_tree_observation(text, source, False)
    elif case in {"cycle", "duplicate_parent", "missing_node", "foreign_citation", "duplicate_key"}:
        if case == "duplicate_key":
            text = '{"extra": false, "extra": true, ' + text[1:]
        code = {"foreign_citation": "citation_mismatch", "duplicate_key": "duplicate_json_key"}.get(case, "tree_graph")
        with pytest.raises(experiment.ProbeError, match=f"tree_output_{code}"):
            experiment.validate_tree_observation(text, source, True)
    else:
        assert experiment.validate_tree_observation(text, source, True) == (answer, expected)


def test_import_recomputes_structured_observation_conflicts_and_pins_prompt(inputs, example, tmp_path):
    report, pdf = example
    v3_report(report, inputs, experiment.TREE_VARIANT)
    crop = archived_crop_fixture(report, inputs, tmp_path)
    report["prompt"] = {"version": experiment.TREE_PROMPT_VERSION, "sha256": experiment.TREE_PROMPT_SHA256}
    answer = observation(report["source"])
    answer["observation"]["direction"] = "left"
    report["raw_output"] = json.dumps(answer)
    report["answer"], report["rotation_consistency"] = experiment.validate_tree_observation(
        report["raw_output"], report["source"], True,
    )
    receipt = verify(report, pdf, inputs, crop_png=crop)
    assert receipt["rotation_consistency_status"] == "direction_conflict"
    assert receipt["semantic_correctness_verified"] is False
    altered = copy.deepcopy(report)
    altered["rotation_consistency"]["status"] = "consistent"
    with pytest.raises(generation.EvidenceError, match="rotation_consistency_changed"):
        verify(altered, pdf, inputs, crop_png=crop)
    report["prompt"] = {"version": generation.SYSTEM_PROMPT_VERSION, "sha256": generation.SYSTEM_PROMPT_SHA256}
    with pytest.raises(generation.EvidenceError, match="prompt_profile_mismatch"):
        verify(report, pdf, inputs, crop_png=crop)


@pytest.mark.parametrize("case,code", [
    ("fenced", "tree_output_fenced_json"), ("trailing_prose", "tree_output_invalid_json"),
    ("partial", "tree_output_invalid_json"), ("abstention", "tree_output_abstention_fields"),
    ("nested", "tree_output_tree_schema"), ("unknown_key", "tree_output_schema"),
    ("missing_field", "tree_output_observation_fields"), ("nonfinite", "tree_output_nonfinite_json_number"),
])
def test_tree_diagnostics_distinguish_parse_status_and_schema_errors(inputs, case, code):
    _, source = experiment.select_source(inputs)
    answer = observation(source)
    if case == "abstention":
        answer["answer_status"] = "insufficient_evidence"
    elif case == "nested":
        answer["observation"]["before"] = {"root": {"label": "H", "left": {"label": "D"}}}
    elif case == "unknown_key":
        answer["extra"] = False
    elif case == "missing_field":
        answer["observation"].pop("caption")
    text = json.dumps(answer)
    if case == "fenced":
        text = "```json\n" + text + "\n```"
    elif case == "trailing_prose":
        text += " extra note"
    elif case == "partial":
        text = text[:-1]
    elif case == "nonfinite":
        text = '{"unexpected": NaN}'
    with pytest.raises(experiment.ProbeError) as raised:
        experiment.validate_tree_observation(text, source, True)
    assert str(raised.value) == code


@pytest.mark.parametrize("case", ["format_recovered", "second_bad", "direction_conflict", "graph", "citation", "no_eos"])
def test_raw_capture_precedes_validation_and_only_one_format_retry_is_allowed(inputs, tmp_path, monkeypatch, case):
    image, source = experiment.select_source(inputs)
    answer = observation(source)
    if case == "direction_conflict":
        answer["observation"]["direction"] = "left"
    elif case == "graph":
        answer["observation"]["before"]["nodes"][-1]["left"] = "H"
    elif case == "citation":
        answer["citation_ids"] = ["unknown"]
    raw = json.dumps(answer)
    bad = "```json\n" + raw + "\n```"
    calls = []
    observed = []
    validate = experiment.validate_tree_observation

    def produce(*args, retry):
        calls.append(retry)
        text = bad if case == "second_bad" or (case == "format_recovered" and not retry) else raw
        return text, {"eos_reached": case != "no_eos", "image_input": {}}

    def capture_check(text, evidence_source, stopped):
        observed.append(text)
        assert (tmp_path / f"raw-attempt-{len(observed)}.txt").read_bytes() == text.encode()
        return validate(text, evidence_source, stopped)

    monkeypatch.setattr(experiment, "generate", produce)
    monkeypatch.setattr(experiment, "measured", lambda torch, operation: (operation(), {"wall_seconds": 1}))
    monkeypatch.setattr(experiment, "validate_tree_observation", capture_check)
    report = {}
    args = (None, None, None, image, source, experiment.TREE_RECOVERY_VARIANT, None, tmp_path, report)
    if case in {"format_recovered", "direction_conflict"}:
        _, result = experiment.generate_tree_attempts(*args)
        assert result["status"] == ("consistent" if case == "format_recovered" else "direction_conflict")
    else:
        with pytest.raises(experiment.ProbeError):
            experiment.generate_tree_attempts(*args)
    assert calls == ([False, True] if case in {"format_recovered", "second_bad"} else [False])
    assert [item["raw_output"] for item in report["generation_attempts"]] == observed
    if len(calls) == 2:
        assert report["generation_attempts"][0]["validation_code"] == "tree_output_fenced_json"
        assert report["generation_attempts"][0]["prompt"] != report["generation_attempts"][1]["prompt"]


@pytest.mark.parametrize("case", ["valid", "too_many", "false_reason", "wrong_prompt", "changed_final", "old_variant",
                                  "bad_first_timing", "changed_grid", "logical_conflict", "wrong_citation"])
def test_import_replays_retry_records_and_counts_both_attempts(inputs, example, tmp_path, case):
    report, pdf = example
    variant = experiment.TREE_RECOVERY_VARIANT
    v3_report(report, inputs, variant)
    crop = archived_crop_fixture(report, inputs, tmp_path)
    report["prompt"] = experiment.experiment_prompt(variant)[0]
    answer = observation(report["source"])
    report["raw_output"] = json.dumps(answer)
    report["answer"], report["rotation_consistency"] = experiment.validate_tree_observation(
        report["raw_output"], report["source"], True,
    )
    final = {key: copy.deepcopy(report[key]) for key in ("raw_output", "generation", "token_usage")}
    first = copy.deepcopy(final)
    first.update(prompt=report["prompt"], raw_output="```json\n" + report["raw_output"] + "\n```",
                 validation_code="tree_output_fenced_json")
    final.update(prompt=experiment.experiment_prompt(variant, retry=True)[0], validation_code=None)
    report["generation_attempts"] = [first, final]
    if case == "too_many":
        report["generation_attempts"].insert(0, copy.deepcopy(first))
    elif case == "false_reason":
        first["validation_code"] = "tree_output_tree_schema"
    elif case == "wrong_prompt":
        final["prompt"] = first["prompt"]
    elif case == "changed_final":
        final["generation"]["wall_seconds"] += 1
    elif case == "old_variant":
        report["generation_variant"] = experiment.TREE_VARIANT
        report["prompt"] = experiment.experiment_prompt(experiment.TREE_VARIANT)[0]
    elif case == "bad_first_timing":
        first["generation"]["wall_seconds"] = -1
    elif case == "changed_grid":
        first["token_usage"].update(image_grid_thw=[1, 16, 32], processed_image_pixels=131072)
    elif case in {"logical_conflict", "wrong_citation"}:
        if case == "logical_conflict":
            answer["observation"]["direction"] = "left"
        else:
            answer["citation_ids"] = ["unknown"]
        first["raw_output"] = json.dumps(answer)
    if case == "valid":
        receipt = verify(report, pdf, inputs, crop_png=crop)
        assert receipt["summary"]["generation_seconds"] == 2
        assert receipt["generation_attempt_count"] == 2 and receipt["total_generated_tokens"] == 200
        assert receipt["semantic_correctness_verified"] is False
    else:
        with pytest.raises(generation.EvidenceError):
            verify(report, pdf, inputs, crop_png=crop)


@pytest.mark.parametrize("variant", ["full-page-1mp-v3", "full-page-2mp-v3", "manual-crop-1mp-v3"])
def test_v3_view_metadata_is_recomputed_without_claiming_semantic_correctness(inputs, example, tmp_path, variant):
    report, pdf = example
    v3_report(report, inputs, variant)
    receipt = verify(report, pdf, inputs, crop_png=archived_crop_fixture(report, inputs, tmp_path))
    assert receipt["image_input"] == report["image_input"]
    assert receipt["semantic_correctness_verified"] is False
    assert receipt["assistant_grounding_review"] == "requires_independent_review"
    assert receipt["summary"]["page_number"] == 12


@pytest.mark.parametrize("case", ["source_sha", "input_sha", "bbox", "pixels", "dimensions", "selection", "mode", "semantic", "review", "variant", "rgb", "rgb_format", "encoder"])
def test_v3_crops_cannot_invent_source_traceability_or_semantic_verification(inputs, example, case):
    report, pdf = example
    v3_report(report, inputs, "manual-crop-1mp-v3")
    view = report["image_input"]
    if case == "source_sha": view["source_image_sha256"] = "0" * 64
    elif case == "input_sha": view["input_image_sha256"] = "0" * 64
    elif case == "bbox": view["bbox"] = [-1, 0, 1, 1]
    elif case == "pixels": view["pixel_bbox"][2] += 1
    elif case == "dimensions": view["input_width"] += 1
    elif case == "selection": view["selection"] = "automatic_retrieval"
    elif case == "mode": view["mode"] = "full_page"
    elif case == "semantic": report["semantic_correctness_verified"] = True
    elif case == "review": report["assistant_grounding_review"] = "verified"
    elif case == "rgb": view["input_pixels_sha256"] = "0" * 64
    elif case == "rgb_format": view["input_pixels_format"] = "unknown"
    elif case == "encoder": view["encoder"]["zlib"] = "unknown"
    else: report["generation_variant"] = "unreviewed-mode"
    with pytest.raises(generation.EvidenceError):
        verify(report, pdf, inputs)


def test_old_reports_cannot_add_a_semantic_pass_flag(inputs, example):
    report, pdf = example
    report["semantic_correctness_verified"] = True
    with pytest.raises(generation.EvidenceError, match="semantic_review_scope"):
        verify(report, pdf, inputs)


def test_reverification_appends_receipt_without_rewriting_original_evidence(inputs, example, tmp_path, monkeypatch):
    report, pdf = example
    source = tmp_path / "download.json"
    data = encoded(report)
    source.write_bytes(data)
    monkeypatch.setattr(generation, "ROOT", tmp_path / "checkout")
    old = {"generation_report_sha256": generation.sha(data), "version": "old-checks"}
    monkeypatch.setattr(generation, "verify", lambda *args, **kwargs: old)
    destination = generation.ROOT / ".local/evaluation/vlm"
    first = generation.import_report(source, inputs, inputs / "pages", pdf, destination)
    original = (Path(first["private_directory"]) / first["verification_receipt"]).read_bytes()
    monkeypatch.setattr(generation, "verify", lambda *args, **kwargs: old | {"version": "new-checks"})
    second = generation.import_report(source, inputs, inputs / "pages", pdf, destination)
    assert second["verification_receipt"] != first["verification_receipt"]
    assert (Path(first["private_directory"]) / first["verification_receipt"]).read_bytes() == original
    assert (Path(first["private_directory"]) / "generation.json").read_bytes() == data
