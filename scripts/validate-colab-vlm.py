"""Offline notebook/pin validation; executes no model or notebook GPU cells."""
import ast
import hashlib
import json
from pathlib import Path
import re


def validate(root: Path) -> dict:
    notebook = root / "notebooks/pixelrag_colab_vlm.ipynb"
    value = json.loads(notebook.read_text(encoding="utf-8"))
    assert value["nbformat"] == 4
    ids, codes = set(), []
    for cell in value["cells"]:
        assert cell["id"] not in ids
        ids.add(cell["id"])
        if cell["cell_type"] == "code":
            assert cell["execution_count"] is None and cell["outputs"] == []
            source = "".join(cell["source"])
            ast.parse(source)
            codes.append(source)
    model = json.loads((root / "notebooks/vlm-model-pin.json").read_text())
    assert model["model_id"] == "Qwen/Qwen3-VL-2B-Instruct"
    assert model["revision"] == "89644892e4d85e24eaac8bacfd4f463576704203"
    assert model["architecture"] == "Qwen3VLForConditionalGeneration"
    assert model["license"] == "apache-2.0" and model["experiment_dtype"] == "float16"
    assert len(model["files"]) == len({item["path"] for item in model["files"]}) == 11
    for item in model["files"]:
        assert Path(item["path"]).name == item["path"] and item["size"] > 0
        assert re.fullmatch(r"[a-f0-9]{64}", item["sha256"])
    code = "\n".join(codes)
    assert model["revision"] in code and "--require-hashes" in code and "--no-deps" in code
    assert "--download" in code and "--verify-inputs" in code
    for filename in ("notebooks/colab_vlm.py", "scripts/prepare-colab-vlm.py"):
        ast.parse((root / filename).read_text(encoding="utf-8"))
    return {"cells": len(ids), "compiled_code_cells": len(codes), "outputs_empty": True,
            "pinned_generation_files": len(model["files"]), "gpu_generation_executed": False,
            "notebook_sha256": hashlib.sha256(notebook.read_bytes()).hexdigest()}


if __name__ == "__main__":
    print(json.dumps(validate(Path(__file__).resolve().parents[1]), indent=2))
