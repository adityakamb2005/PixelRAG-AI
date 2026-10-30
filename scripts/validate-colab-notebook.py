"""Offline notebook structure/syntax/pin checks; never executes GPU cells."""
import ast
import hashlib
import json
from pathlib import Path
import re
import tomllib


def pinned_versions(path: Path) -> dict[str, str]:
    raw = "\n".join(line for line in path.read_text().splitlines() if not line.startswith("#"))
    versions = {}
    for line in raw.replace("\\\n", " ").splitlines():
        if not line.strip():
            continue
        tokens = line.split()
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s;]+)", tokens[0])
        assert match and len(tokens) > 1, "Unpinned or unhashed dependency"
        assert all(re.fullmatch(r"--hash=sha256:[a-f0-9]{64}", token) for token in tokens[1:])
        name, version = match.groups()
        assert name not in versions
        versions[name] = version
    return versions


def validate_profile(root: Path) -> dict[str, str]:
    versions = pinned_versions(root / "notebooks/deps/colab-t4-py313.lock")
    assert not any(name.startswith(("torch", "triton", "nvidia", "cuda", "cudnn", "pytorch")) for name in versions)
    production = pinned_versions(root / "services/ai/requirements-gpu.lock")
    cpu = tomllib.loads((root / "services/ai/uv.lock").read_text())["package"]
    production.update({package["name"]: package["version"] for package in cpu if "registry" in package["source"]})
    assert all(production.get(name) == version for name, version in versions.items())
    assert {"transformers", "faiss-cpu", "pillow", "numpy"} <= versions.keys()
    return versions


def validate(root: Path) -> dict:
    path = root / "notebooks/pixelrag_colab_t4.ipynb"
    notebook = json.loads(path.read_text(encoding="utf-8"))
    assert (notebook["nbformat"], notebook["nbformat_minor"]) == (4, 5)
    assert notebook["metadata"]["kernelspec"]["name"] == "python3"
    seen = set()
    codes = []
    for cell in notebook["cells"]:
        assert cell["id"] not in seen
        seen.add(cell["id"])
        assert cell["cell_type"] in {"code", "markdown"}
        assert isinstance(cell["source"], list)
        if cell["cell_type"] == "code":
            assert cell["execution_count"] is None and cell["outputs"] == []
            source = "".join(cell["source"])
            ast.parse(source, filename=f"{path.name}:{cell['id']}")
            codes.append(source)
    code = "\n".join(codes)
    pin = json.loads((root / "services/ai/src/pixelrag_ai/model-pin.json").read_text())
    assert pin["revision"] in code
    assert "pixelrag_ai.model_snapshot" in code and '"--download"' in code
    assert "--preflight" in code and "colab_t4.py" in code
    assert "--ignore-requires-python" not in code
    for item in ("colab-t4-py313.lock", "--require-hashes", "--no-deps", "--no-build-isolation"):
        assert item in code
    ast.parse((root / "notebooks/colab_t4.py").read_text())
    ast.parse((root / "notebooks/colab_retrieval.py").read_text())
    assert "colab_retrieval.py" in code and '"--expected-pages", "20"' in code
    # The labels cell is intentionally downstream of the real search invocation.
    assert code.index('"--queries"') < code.index('LABELS = {"ll": [7]')
    assert '"--evaluate-report"' in code and '"--evaluation-output"' in code
    versions = validate_profile(root)
    return {"cells": len(seen), "compiled_code_cells": len(codes), "outputs_empty": True,
            "model_revision": pin["revision"], "executed_gpu_cells": False,
            "isolated_non_cuda_packages": len(versions),
            "notebook_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


if __name__ == "__main__":
    print(json.dumps(validate(Path(__file__).resolve().parents[1]), indent=2))
