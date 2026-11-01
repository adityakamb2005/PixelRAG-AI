"""Isolated, interactive generation experiment. Never an application VLM adapter."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import sys
from uuid import NAMESPACE_URL, uuid5

from PIL import Image

from colab_t4 import ProbeError, load_fp16, measured, memory, preflight, runtime_modules
from pixelrag_ai.model_snapshot import SnapshotError, _root, _verify_file
from pixelrag_ai.models import AnswerResponse
from pixelrag_ai.vlm import SYSTEM_PROMPT, SYSTEM_PROMPT_SHA256, SYSTEM_PROMPT_VERSION

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "colab-t4-fp16-single-page-vlm-v1"
MAX_PIXELS = 1_048_576
MAX_NEW_TOKENS = 512


def evidence_module():
    spec = importlib.util.spec_from_file_location("vlm_input_evidence", ROOT / "scripts/import-colab-results.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pin() -> dict:
    return json.loads((ROOT / "notebooks/vlm-model-pin.json").read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def regular(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ProbeError("unsafe_or_oversized_input")
    return path.read_bytes()


def select_source(inputs: Path, pages: Path | None = None) -> tuple[Path, dict]:
    """Use actual rank one, never a relevance label or a requested page number."""
    if inputs.is_symlink() or not inputs.is_dir():
        raise ProbeError("unsafe_input_directory")
    evidence = evidence_module()
    raw_bytes = regular(inputs / "retrieval.json", 5_000_000)
    eval_bytes = regular(inputs / "evaluation.json", 5_000_000)
    evidence.verify_reports(raw_bytes, eval_bytes)
    raw = evidence.parse(raw_bytes)
    queries = [query for query in raw["queries"] if query["id"] == "ll"]
    if len(queries) != 1 or not queries[0]["hits"]:
        raise ProbeError("missing_ll_retrieval")
    query = queries[0]
    hit = query["hits"][0]
    # verify_reports validates ordering, page/row and image metadata against pages.
    path = (inputs / hit["image"]["path"] if pages is None
            else pages / Path(hit["image"]["path"]).name)
    regular(path, 52_428_800)
    if path.parent.is_symlink() or digest(path) != hit["image"]["sha256"]:
        raise ProbeError("source_image_checksum_mismatch")
    with Image.open(path) as image:
        if (image.format != "PNG" or image.size != (hit["image"]["width"], hit["image"]["height"])
                or image.width * image.height > 25_000_000):
            raise ProbeError("source_image_mapping_mismatch")
        image.verify()
    page = hit["page_number"]
    return path, {
        "retrieval_report_sha256": evidence.sha(raw_bytes),
        "evaluation_report_sha256": evidence.sha(eval_bytes),
        "pdf_sha256": raw["pdf"]["sha256"], "embedding_model_revision": raw["model_revision"],
        "query": query["query"], "query_id": query["id"], "rank": hit["rank"],
        "row": hit["row"], "page_number": page, "score": hit["score"], "image": hit["image"],
        # Experiment identity deliberately does not impersonate an ingested document/page.
        "citation_id": str(uuid5(NAMESPACE_URL, f"pixelrag:colab-evaluation:{raw['pdf']['sha256']}:page:{page}")),
        "citation_scope": "experiment-only-not-an-application-source",
    }


def verify_vlm_snapshot(snapshot: Path) -> dict:
    model = pin()
    root = _root(snapshot, model)
    for item in model["files"]:
        _verify_file(root, item)
    config = json.loads((root / "config.json").read_text())
    if (config.get("architectures") != [model["architecture"]]
            or config.get("model_type") != "qwen3_vl" or config.get("auto_map")):
        raise ProbeError("vlm_snapshot_identity_mismatch")
    return {"revision": model["revision"], "verified_files": len(model["files"])}


def download(snapshot: Path) -> dict:
    """Only explicit public weight downloads; document data is never sent to the Hub."""
    from huggingface_hub import snapshot_download
    model = pin()
    root = _root(snapshot, model)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Reject existing unsafe/corrupt files before allowing cache reuse.
    for item in model["files"]:
        destination = root / item["path"]
        if destination.exists() or destination.is_symlink():
            _verify_file(root, item)
    snapshot_download(repo_id=model["model_id"], revision=model["revision"],
                      allow_patterns=[item["path"] for item in model["files"]],
                      local_dir=str(root), max_workers=1, token=False)
    return verify_vlm_snapshot(root)


def validate_answer(text: str, source: dict, stopped: bool) -> AnswerResponse:
    if not stopped:
        raise ProbeError("generation_truncated_or_no_eos")
    try:
        raw = evidence_module().parse(text.encode("utf-8"))
        answer = AnswerResponse.model_validate(raw | {"model": pin()["model_id"]})
        allowed = [source["citation_id"]]
        if (len(set(answer.citation_ids)) != len(answer.citation_ids)
                or not {str(value) for value in answer.citation_ids} <= set(allowed)
                or (answer.answer_status == "grounded" and not answer.citation_ids)
                or (answer.answer_status == "insufficient_evidence" and answer.citation_ids)
                or not answer.content.strip()):
            raise ValueError("invalid citation set")
        return answer
    except (ValueError, TypeError):
        raise ProbeError("invalid_experimental_answer") from None


def generate(torch, model, processor, image: Path, source: dict) -> tuple[str, dict]:
    with Image.open(image) as original:
        page = original.convert("RGB")
    try:
        messages = [{"role": "system", "content": [{"type": "text", "text": SYSTEM_PROMPT}]}, {"role": "user", "content": [
            {"type": "image", "image": page},
            {"type": "text", "text": f"Question: {source['query']}\nCitation ID: {source['citation_id']}; page {source['page_number']}."},
        ]}]
        inputs = processor.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt",
            images_kwargs={"min_pixels": 65_536, "max_pixels": MAX_PIXELS},
        ).to("cuda:0")
        count = inputs["input_ids"].shape[-1]
        if count > 4096:
            raise ProbeError("input_token_budget_exceeded")
        grid = inputs["image_grid_thw"]
        if tuple(grid.shape) != (1, 3):
            raise ProbeError("unexpected_visual_input_count")
        shape = [int(value) for value in grid[0].tolist()]
        pixels = shape[0] * shape[1] * shape[2] * 16 * 16
        if shape[0] != 1 or not 0 < pixels <= MAX_PIXELS:
            raise ProbeError("visual_input_budget_exceeded")
        def finite_logits(input_ids, scores):
            if (torch.isnan(scores).any().item() or torch.isposinf(scores).any().item()
                    or not torch.isfinite(scores).any(dim=-1).all().item()):
                raise ProbeError("nonfinite_generation_logits")
            return scores
        with torch.inference_mode():
            output = model.generate(**inputs, do_sample=False, max_new_tokens=MAX_NEW_TOKENS,
                                    logits_processor=[finite_logits])
        tokens = output[0, count:]
        eos = model.generation_config.eos_token_id
        eos_ids = eos if isinstance(eos, list) else [eos]
        stopped = len(tokens) > 0 and int(tokens[-1].item()) in eos_ids
        return processor.decode(tokens, skip_special_tokens=True), {
            "input_tokens": int(count), "generated_tokens": int(len(tokens)), "eos_reached": stopped,
            "max_new_tokens": MAX_NEW_TOKENS, "max_image_pixels": MAX_PIXELS,
            "image_grid_thw": shape, "processed_image_pixels": pixels,
        }
    finally:
        page.close()


def run(inputs: Path, snapshot: Path, output: Path) -> dict:
    image, source = select_source(inputs)
    verified = verify_vlm_snapshot(snapshot)
    if importlib.metadata.version("transformers") != "4.57.1":
        raise ProbeError("vlm_transformers_profile_mismatch")
    torch, torchvision = runtime_modules()
    runtime = preflight(torch, torchvision)
    from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    report = {
        "schema_version": 1, "profile": PROFILE, "completed": False,
        "production_pipeline_verified": False, "hosted_vlm_verified": False,
        "clickable_citations_verified": False, "human_grounding_review": "pending",
        "source": source, "runtime": runtime, "snapshot": verified,
        "model_id": pin()["model_id"], "model_revision": pin()["revision"],
        "model_pin_sha256": digest(ROOT / "notebooks/vlm-model-pin.json"),
        "selected_dtype": "float16", "attention": "sdpa", "production_configuration_changed": False,
        "prompt": {"version": SYSTEM_PROMPT_VERSION, "sha256": SYSTEM_PROMPT_SHA256},
        "packages": {name: importlib.metadata.version(name) for name in
                     ("transformers", "huggingface-hub", "safetensors", "Pillow")},
    }
    try:
        (model, processor), report["model_load"] = measured(torch, lambda: load_fp16(
            torch, snapshot, Qwen3VLForConditionalGeneration, AutoProcessor))
        (text, generation), report["generation"] = measured(torch, lambda: generate(torch, model, processor, image, source))
        report.update(raw_output=text, token_usage=generation)
        answer = validate_answer(text, source, generation["eos_reached"])
        report.update(answer=answer.model_dump(mode="json"), completed=True, output_contract_valid=True)
    except Exception as exc:
        report.update(error_code=str(exc) if isinstance(exc, ProbeError) else "model_runtime_failed",
                      error_type=type(exc).__name__, output_contract_valid=False)
        try:
            report["failure_gpu_memory"] = memory(torch)
        except Exception:
            pass
        raise
    finally:
        # Private raw output is preserved on schema/citation failure; never silently repaired.
        (output / "generation.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--verify-inputs", action="store_true")
    args = parser.parse_args()
    os.environ.update(HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1", WANDB_DISABLED="true")
    try:
        if args.verify_inputs:
            _, source = select_source(args.inputs)
            print(json.dumps({"inputs_verified": True, "page_number": source["page_number"], "rank": source["rank"]}))
        elif args.download:
            print(json.dumps(download(args.snapshot)))
        else:
            os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
            result = run(args.inputs, args.snapshot, args.output)
            print(json.dumps({"completed": result["completed"], "human_grounding_review": "pending",
                              "production_pipeline_verified": False}))
    except Exception as exc:
        # Third-party exceptions can contain local paths/prompts; keep console output safe.
        print(json.dumps({"completed": False, "code": str(exc) if isinstance(exc, (ProbeError, SnapshotError))
                          else "experiment_failed_inspect_private_report",
                          "production_pipeline_verified": False}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
