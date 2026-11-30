"""CPU safety/contract tests. Synthetic fixtures are never VLM evidence."""
import copy
from contextlib import nullcontext
import importlib.util
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import numpy as np
from PIL import Image
import pytest

from test_colab_evidence import reports, synthetic_report

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "notebooks"))
import colab_vlm as vlm


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def inputs(tmp_path):
    directory = tmp_path / "inputs"
    (directory / "pages").mkdir(parents=True)
    raw = synthetic_report()  # Deliberately top-one page 12, page 7 at rank five.
    path = directory / "pages/page-12.png"
    Image.new("RGB", (6, 8), "white").save(path)
    raw["pages"][11]["image"].update(sha256=vlm.digest(path), width=6, height=8)
    for query in raw["queries"]:
        query["hits"][0]["image"] = copy.deepcopy(raw["pages"][11]["image"])
    first, second = reports(raw)
    (directory / "retrieval.json").write_bytes(first)
    (directory / "evaluation.json").write_bytes(second)
    return directory


def test_selection_uses_rank_not_ll_label_and_binds_original_mapping(inputs):
    path, source = vlm.select_source(inputs)
    assert path.name == "page-12.png"
    assert (source["rank"], source["row"], source["page_number"]) == (1, 11, 12)
    assert source["image"]["sha256"] == vlm.digest(path)
    assert source["citation_scope"] == "experiment-only-not-an-application-source"
    assert vlm.select_source(inputs)[1]["citation_id"] == source["citation_id"]


@pytest.mark.parametrize("case", ["report", "image", "dimensions", "missing"])
def test_tampering_or_missing_source_stops_before_any_generation(inputs, case, monkeypatch):
    path = inputs / "pages/page-12.png"
    if case == "report":
        (inputs / "retrieval.json").write_text("{}")
    elif case == "image":
        path.write_bytes(b"changed private input")
    elif case == "dimensions":
        Image.new("RGB", (8, 6), "white").save(path)
    else:
        path.unlink()
    runtime = Mock(side_effect=AssertionError("must not import GPU runtime"))
    monkeypatch.setattr(vlm, "runtime_modules", runtime)
    with pytest.raises((ValueError, vlm.ProbeError)):
        vlm.run(inputs, inputs / "missing-model", inputs / "output")
    runtime.assert_not_called()


def answer(source, **updates):
    value = {"content": "Synthetic parser fixture, not model output.", "answer_status": "grounded",
             "citation_ids": [source["citation_id"]]}
    return json.dumps(value | updates)


@pytest.mark.parametrize("case", ["unknown", "duplicate", "no_citation", "insufficient_with_citation",
                                   "empty", "prose", "truncated", "duplicate_json", "nan"])
def test_invalid_generation_fails_closed(inputs, case):
    source = vlm.select_source(inputs)[1]
    text, stopped = answer(source), True
    if case == "unknown":
        text = answer(source, citation_ids=["11111111-1111-4111-8111-111111111111"])
    elif case == "duplicate":
        text = answer(source, citation_ids=[source["citation_id"]] * 2)
    elif case == "no_citation":
        text = answer(source, citation_ids=[])
    elif case == "insufficient_with_citation":
        text = answer(source, answer_status="insufficient_evidence")
    elif case == "empty":
        text = answer(source, content="  ")
    elif case == "prose":
        text = "```json\n" + text + "\n```"
    elif case == "truncated":
        stopped = False
    elif case == "duplicate_json":
        text = '{"content":"one","content":"two"}'
    elif case == "nan":
        text = '{"content":NaN}'
    with pytest.raises(vlm.ProbeError):
        vlm.validate_answer(text, source, stopped)


def test_valid_abstention_and_citation_schema_do_not_claim_grounding_quality(inputs):
    source = vlm.select_source(inputs)[1]
    result = vlm.validate_answer(answer(source), source, True)
    assert str(result.citation_ids[0]) == source["citation_id"]
    result = vlm.validate_answer(answer(source, answer_status="insufficient_evidence", citation_ids=[]), source, True)
    assert result.answer_status == "insufficient_evidence" and result.citation_ids == []


def test_bundle_requires_original_pdf_hash_and_keeps_private_payload_out_of_sources(inputs, tmp_path):
    builder = load_script("prepare-colab-vlm")
    pdf = tmp_path / "permitted.pdf"
    pdf.write_bytes(b"wrong PDF")
    destination = tmp_path / "exports"
    with pytest.raises(ValueError, match="original_pdf_hash"):
        builder.prepare(inputs, pdf, destination)
    assert not destination.exists()
    pdf.write_bytes(b"%PDF-synthetic identity only")
    receipt = builder.prepare(inputs, pdf, destination)
    with zipfile.ZipFile(receipt["archive"]) as archive:
        names = archive.namelist()
        assert "inputs/pages/page-12.png" in names and "inputs/pages/page-7.png" not in names
        assert "inputs/retrieval.json" in names and "notebooks/vlm-model-pin.json" in names
        assert "notebooks/deps/colab-t4-py313-legacy-v1.lock" in names
        assert "services/ai/src/pixelrag_ai/vlm.py" in names
        assert "services/ai/src/pixelrag_ai/main.py" not in names
        assert not any(name.endswith((".pdf", ".faiss", ".npz", ".safetensors")) or ".env" in name for name in names)
    assert receipt["inference_executed"] is False
    assert builder.prepare(inputs, pdf, destination)["archive"] != receipt["archive"]


@pytest.mark.parametrize("filename", ["retrieval.json", "evaluation.json", "pages/page-12.png"])
def test_bundle_rechecks_the_bytes_it_writes_after_selection(inputs, tmp_path, monkeypatch, filename):
    builder = load_script("prepare-colab-vlm")
    pdf = tmp_path / "permitted.pdf"
    pdf.write_bytes(b"%PDF-synthetic identity only")
    destination = tmp_path / "exports"
    def select_then_change(*args):
        result = vlm.select_source(*args)
        (inputs / filename).write_bytes(b"unexpected private replacement")
        return result

    monkeypatch.setattr(builder, "select_source", select_then_change)
    with pytest.raises(ValueError, match="bundle_input_changed"):
        builder.prepare(inputs, pdf, destination)
    assert not destination.exists()


@pytest.mark.parametrize(("limit", "error", "code"), [
    ("MAX_EXPANDED", vlm.ProbeError, "unsafe_or_oversized_input"),
    ("MAX_ARCHIVE", ValueError, "bundle_exceeds_upload_limit"),
])
def test_bundle_fails_before_creating_output_when_notebook_limits_are_exceeded(inputs, tmp_path, monkeypatch, limit, error, code):
    builder = load_script("prepare-colab-vlm")
    pdf = tmp_path / "permitted.pdf"
    pdf.write_bytes(b"%PDF-synthetic identity only")
    destination = tmp_path / "exports"
    monkeypatch.setattr(builder, limit, 1024)
    with pytest.raises(error, match=code):
        builder.prepare(inputs, pdf, destination)
    assert not destination.exists()


def test_bundle_rejects_public_checkout_output_before_reading_private_inputs(tmp_path, monkeypatch):
    builder = load_script("prepare-colab-vlm")
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    destination = tmp_path / "docs/exports"
    with pytest.raises(ValueError, match="in_checkout_destination_must_be_private"):
        builder.prepare(tmp_path / "missing", tmp_path / "missing.pdf", destination)
    assert not destination.exists()


def test_regular_input_reads_at_most_one_extra_byte_if_size_changes(tmp_path, monkeypatch):
    path = tmp_path / "small"
    path.write_bytes(b"x")
    later = io.BytesIO(b"longer replacement")
    read = Mock(wraps=later.read)
    monkeypatch.setattr(later, "read", read)
    monkeypatch.setattr(Path, "open", lambda *args: later)
    with pytest.raises(vlm.ProbeError, match="oversized_input"):
        vlm.regular(path, 4)
    read.assert_called_once_with(5)


def test_generation_pin_is_distinct_from_embedding_and_no_gpu_execution_outputs():
    assert vlm.pin()["model_id"] != vlm.evidence_module().model_pin()["model_id"]
    result = load_script("validate-colab-vlm").validate(ROOT)
    assert result["outputs_empty"] is True and result["gpu_generation_executed"] is False


def test_snapshot_verification_blocks_missing_and_modified_files(tmp_path, monkeypatch):
    model = {"revision": "a" * 40, "architecture": "Qwen3VLForConditionalGeneration"}
    snapshot = tmp_path / model["revision"]
    snapshot.mkdir()
    config = snapshot / "config.json"
    config.write_text(json.dumps({"architectures": [model["architecture"]], "model_type": "qwen3_vl"}))
    model["files"] = [{"path": "config.json", "size": config.stat().st_size, "sha256": vlm.digest(config)}]
    monkeypatch.setattr(vlm, "pin", lambda: model)
    assert vlm.verify_vlm_snapshot(snapshot)["verified_files"] == 1
    config.write_text("{}")
    with pytest.raises(ValueError, match="checksum"):
        vlm.verify_vlm_snapshot(snapshot)
    config.unlink()
    with pytest.raises(ValueError, match="missing_or_unsafe"):
        vlm.verify_vlm_snapshot(snapshot)


@pytest.fixture
def minimal_snapshot(tmp_path, monkeypatch):
    """Small checksum fixture only; never a runnable model or GPU validation."""
    model = {"revision": "a" * 40, "architecture": "Qwen3VLForConditionalGeneration", "model_id": "fixture/model"}
    snapshot = tmp_path / model["revision"]
    snapshot.mkdir()
    config = snapshot / "config.json"
    config.write_text(json.dumps({"architectures": [model["architecture"]], "model_type": "qwen3_vl"}))
    model["files"] = [{"path": "config.json", "size": config.stat().st_size, "sha256": vlm.digest(config)}]
    monkeypatch.setattr(vlm, "pin", lambda: model)
    return snapshot


@pytest.mark.parametrize("name", ["processor_config.json", "added_tokens.json", "model.py", "pytorch_model.bin",
                                  "model.safetensors.index.json", "nested/model.py",
                                  ".cache/huggingface/download/unreviewed.py",
                                  ".cache/huggingface/download/hash.incomplete"])
def test_generation_snapshot_rejects_unpinned_loadable_files(minimal_snapshot, name):
    extra = minimal_snapshot / name
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text("unreviewed fixture, never executable")
    with pytest.raises(ValueError, match="snapshot_unreviewed_entry"):
        vlm.verify_vlm_snapshot(minimal_snapshot)


def test_generation_snapshot_permits_only_safe_hub_download_metadata(minimal_snapshot):
    cache = minimal_snapshot / ".cache/huggingface"
    (cache / "download").mkdir(parents=True)
    (cache / ".gitignore").write_text("*")
    for name in ("config.json.metadata", "config.json.lock"):
        (cache / "download" / name).write_text("cache metadata fixture")
    assert vlm.verify_vlm_snapshot(minimal_snapshot)["verified_files"] == 1


def test_generation_snapshot_rejects_directory_links(minimal_snapshot, tmp_path):
    external = tmp_path / "external"
    external.mkdir()
    try:
        (minimal_snapshot / ".cache").symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("Creating directory symlinks is unavailable on this host")
    with pytest.raises(vlm.SnapshotError, match="^snapshot_unreviewed_entry$"):
        vlm.verify_vlm_snapshot(minimal_snapshot)


def test_generation_download_does_not_contact_hub_for_unsafe_existing_snapshot(minimal_snapshot, monkeypatch):
    (minimal_snapshot / "processor_config.json").write_text("unreviewed fixture")
    download = Mock(side_effect=AssertionError("Hub must not be called for an unsafe snapshot"))
    monkeypatch.setattr("pixelrag_ai.model_snapshot.urllib.request.build_opener", download)
    with pytest.raises(ValueError, match="snapshot_unreviewed_entry"):
        vlm.download(minimal_snapshot)
    download.assert_not_called()


def test_generation_recovers_from_new_hub_bookkeeping_without_accepting_it(minimal_snapshot, tmp_path, monkeypatch):
    cache = minimal_snapshot / ".cache/huggingface"
    (cache / "trees").mkdir(parents=True)
    (cache / "CACHEDIR.TAG").write_text("fixture cache marker")
    (cache / "trees" / f"{minimal_snapshot.name}.json").write_text("{}")
    with pytest.raises(ValueError, match="snapshot_unreviewed_entry"):
        vlm.verify_vlm_snapshot(minimal_snapshot)
    target = tmp_path / "verified" / minimal_snapshot.name
    opener = Mock()
    monkeypatch.setattr("pixelrag_ai.model_snapshot.urllib.request.build_opener", lambda *_: opener)
    assert vlm.download(target, minimal_snapshot) == {
        "revision": minimal_snapshot.name, "verified_files": 1, "reused_files": 1,
    }
    assert {path.name for path in target.iterdir()} == {"config.json"}
    assert (target / "config.json").read_bytes() == (minimal_snapshot / "config.json").read_bytes()
    assert (cache / "CACHEDIR.TAG").exists() and (cache / "trees").exists()
    opener.open.assert_not_called()


def test_generation_never_publishes_corrupt_cached_bytes(minimal_snapshot, tmp_path, monkeypatch):
    source_file = minimal_snapshot / "config.json"
    source_file.write_bytes(b"x" * source_file.stat().st_size)
    target = tmp_path / "verified" / minimal_snapshot.name
    opener = Mock()
    monkeypatch.setattr("pixelrag_ai.model_snapshot.urllib.request.build_opener", lambda *_: opener)
    with pytest.raises(ValueError, match="snapshot_checksum_mismatch"):
        vlm.download(target, minimal_snapshot)
    assert not list(target.iterdir())
    opener.open.assert_not_called()


def test_invalid_generation_receipt_is_private_incomplete_and_not_production(inputs, tmp_path, monkeypatch):
    source = vlm.select_source(inputs)[1]
    monkeypatch.setattr(vlm, "verify_vlm_snapshot", lambda _: {"verified_files": 11})
    monkeypatch.setattr(vlm.importlib.metadata, "version", lambda name: vlm.dependency_versions()[name.lower().replace("_", "-")])
    monkeypatch.setattr(vlm, "runtime_modules", lambda: (None, None))
    monkeypatch.setattr(vlm, "preflight", lambda *_, **__: {"synthetic": True})
    monkeypatch.setattr(vlm, "load_fp16", lambda *_: (None, None))
    monkeypatch.setattr(vlm, "measured", lambda _, fn: (fn(), {"synthetic": True}))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(AutoProcessor=None, Qwen3VLForConditionalGeneration=None))
    monkeypatch.setattr(vlm, "generate", lambda *_: (answer(source, citation_ids=[]), {"eos_reached": True}))
    output = tmp_path / "private-output"
    with pytest.raises(vlm.ProbeError):
        vlm.run(inputs, tmp_path, output)
    result = json.loads((output / "generation.json").read_text())
    assert result["completed"] is False and result["output_contract_valid"] is False
    assert result["production_pipeline_verified"] is False and result["hosted_vlm_verified"] is False
    assert result["human_grounding_review"] == "pending" and "raw_output" in result
    assert result["prompt"] == {"version": vlm.SYSTEM_PROMPT_VERSION, "sha256": vlm.SYSTEM_PROMPT_SHA256}


def generation_interfaces(grid=(1, 32, 32), score=0.0):
    class Batch(dict):
        def to(self, device):
            assert device == "cuda:0"
            return self
    processor = Mock()
    processor.apply_chat_template.return_value = Batch(
        input_ids=np.zeros((1, 5), dtype=np.int64), image_grid_thw=np.array([grid]))
    processor.decode.return_value = "synthetic test output"
    torch = SimpleNamespace(inference_mode=nullcontext, isnan=np.isnan, isposinf=np.isposinf,
                            isfinite=lambda value: SimpleNamespace(any=lambda dim: np.isfinite(value).any(axis=dim)))
    model = Mock(generation_config=SimpleNamespace(eos_token_id=[151645, 151643]))
    def generate(**kwargs):
        for callback in kwargs["logits_processor"]:
            callback(kwargs["input_ids"], np.array([[score, score]]))
        return np.array([[0, 0, 0, 0, 0, 100, 151645]])
    model.generate.side_effect = generate
    return torch, model, processor


def test_native_processor_messages_pixels_and_generation_contract(inputs):
    image, source = vlm.select_source(inputs)
    torch, model, processor = generation_interfaces()
    text, stats = vlm.generate(torch, model, processor, image, source)
    messages = processor.apply_chat_template.call_args.args[0]
    # Exact native ProcessorMixin tokenization iterates every message content as typed blocks.
    assert all(isinstance(message["content"], list) for message in messages)
    assert messages[0]["content"][0]["text"] == vlm.SYSTEM_PROMPT
    assert processor.apply_chat_template.call_args.kwargs["images_kwargs"]["max_pixels"] == vlm.MAX_PIXELS
    assert model.generate.call_args.kwargs["do_sample"] is False
    assert model.generate.call_args.kwargs["max_new_tokens"] == 512
    assert text == "synthetic test output" and stats["eos_reached"] is True
    assert stats["generated_tokens"] == 2 and stats["processed_image_pixels"] == 262144


@pytest.mark.parametrize("grid", [(1, 128, 128), (2, 32, 32), (1, -2, -2), (1, 31, 32)])
def test_actual_processor_grid_budget_is_checked_before_generate(inputs, grid):
    image, source = vlm.select_source(inputs)
    torch, model, processor = generation_interfaces(grid)
    with pytest.raises(vlm.ProbeError, match="visual_input_budget_exceeded"):
        vlm.generate(torch, model, processor, image, source)
    model.generate.assert_not_called()


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_fp16_logits_cannot_produce_an_accepted_answer(inputs, score):
    image, source = vlm.select_source(inputs)
    torch, model, processor = generation_interfaces(score=score)
    with pytest.raises(vlm.ProbeError, match="nonfinite_generation_logits"):
        vlm.generate(torch, model, processor, image, source)


@pytest.mark.parametrize("variant,limit", [("full-page-1mp-v3", 1048576), ("full-page-2mp-v3", 2097152)])
def test_resolution_experiment_preserves_query_source_and_output_budget(inputs, variant, limit):
    image, source = vlm.select_source(inputs)
    torch, model, processor = generation_interfaces()
    _, stats = vlm.generate(torch, model, processor, image, source, variant)
    assert processor.apply_chat_template.call_args.kwargs["images_kwargs"]["max_pixels"] == limit
    assert model.generate.call_args.kwargs["max_new_tokens"] == 512
    text = processor.apply_chat_template.call_args.args[0][-1]["content"][-1]["text"]
    assert text == f"Question: {source['query']}\nCitation ID: {source['citation_id']}; page {source['page_number']}."
    assert stats["image_input"]["mode"] == "full_page"
    assert stats["image_input"]["input_image_sha256"] == source["image"]["sha256"]
    assert stats["image_input"]["bbox"] is None and stats["image_input"]["selection"] == "retrieved_page"


def test_explicit_crop_preserves_original_page_traceability_and_deterministic_bytes(inputs):
    image, source = vlm.select_source(inputs)
    original_source = copy.deepcopy(source)
    region, metadata = vlm.prepare_image(image, source, "manual-crop-1mp-v3", [0.2, 0.1, 0.8, 0.6])
    try:
        assert metadata["pixel_bbox"] == [1, 0, 5, 5]  # floor/ceil on the 6x8 fixture.
        assert region.size == (4, 5) and metadata["selection"] == "manual_experiment"
        assert metadata["source_image_sha256"] == source["image"]["sha256"]
        assert metadata["input_image_sha256"] != metadata["source_image_sha256"]
        assert metadata["input_pixels_sha256"] == vlm.hashlib.sha256(region.tobytes()).hexdigest()
        assert metadata["input_pixels_format"] == "RGB8-row-major"
        assert metadata["encoder"] == vlm.crop_encoder()
        second, repeated = vlm.prepare_image(image, source, "manual-crop-1mp-v3", metadata["bbox"])
        second.close()
        assert repeated == metadata and source == original_source
    finally:
        region.close()


@pytest.mark.parametrize("variant,crop", [
    ("full-page-1mp-v3", [0, 0, 1, 1]), ("manual-crop-1mp-v3", None),
    ("manual-crop-1mp-v3", [0.8, 0, 0.2, 1]), ("manual-crop-1mp-v3", [0, -0.1, 1, 1]),
    ("manual-crop-1mp-v3", [0, 0, float("nan"), 1]), ("manual-crop-1mp-v3", [False, 0, 1, 1]),
])
def test_invalid_region_or_profile_stops_before_any_model_call(inputs, variant, crop):
    image, source = vlm.select_source(inputs)
    torch, model, processor = generation_interfaces()
    with pytest.raises(vlm.ProbeError):
        vlm.generate(torch, model, processor, image, source, variant, crop)
    processor.apply_chat_template.assert_not_called()
    model.generate.assert_not_called()


def test_actual_grid_accepts_2mp_only_for_the_controlled_higher_resolution_variant(inputs):
    image, source = vlm.select_source(inputs)
    torch, model, processor = generation_interfaces((1, 64, 96))
    with pytest.raises(vlm.ProbeError, match="visual_input_budget_exceeded"):
        vlm.generate(torch, model, processor, image, source)
    model.generate.assert_not_called()
    _, stats = vlm.generate(torch, model, processor, image, source, "full-page-2mp-v3")
    assert stats["processed_image_pixels"] == 1572864 and stats["max_image_pixels"] == 2097152


@pytest.mark.parametrize("unsafe_name", ["../escape.py", "inputs/../../escape.png", "inputs/pages/page-12.png:stream"])
def test_notebook_rejects_archive_traversal_before_extraction(tmp_path, monkeypatch, unsafe_name):
    import ast
    import io
    from types import ModuleType
    notebook = json.loads((ROOT / "notebooks/pixelrag_colab_vlm.ipynb").read_text())
    source = next("".join(cell["source"]) for cell in notebook["cells"]
                  if cell["cell_type"] == "code" and "archive.infolist()" in "".join(cell["source"]))
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(unsafe_name, "malicious archive fixture")
    google, colab = ModuleType("google"), ModuleType("google.colab")
    colab.files = SimpleNamespace(upload=lambda: {"fixture.zip": stream.getvalue()})
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    # Redirect the notebook's fixed Colab scratch root for this offline test only.
    source = source.replace('/content/pixelrag-vlm', tmp_path.as_posix() + '/scratch')
    with pytest.raises(RuntimeError, match="unsafe archive member"):
        exec(compile(ast.parse(source), "notebook-source-upload", "exec"), {})
    assert not (tmp_path / "scratch").exists()
