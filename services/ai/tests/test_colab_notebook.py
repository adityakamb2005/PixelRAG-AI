"""Offline experiment safety tests. Fake CUDA interfaces never prove inference."""
import importlib.util
import importlib.metadata
import io
import json
from pathlib import Path
import stat
import sys
import shutil
from types import SimpleNamespace
from types import ModuleType
from unittest.mock import Mock
import zipfile

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("colab_t4_probe", ROOT / "notebooks/colab_t4.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_archived_and_current_dependency_profiles_are_exact_and_distinct(monkeypatch):
    assert len(probe.dependency_versions(probe.LEGACY_DEPENDENCY_PROFILE)) == 31
    versions = probe.dependency_versions()
    assert len(versions) == 33
    assert versions["pillow"] == "13.0.0" and versions["starlette"] == "1.10.0"
    assert probe.dependency_versions(probe.LEGACY_DEPENDENCY_PROFILE)["pillow"] == "11.2.1"
    with pytest.raises(probe.ProbeError, match="unknown_dependency_profile"):
        probe.dependency_versions("unreviewed")
    monkeypatch.setattr(probe.importlib.metadata, "version", lambda name: versions[name])
    assert probe.verify_dependencies() == probe.dependency_identity()
    monkeypatch.setattr(probe.importlib.metadata, "version", lambda name: "unreviewed")
    with pytest.raises(probe.ProbeError, match="experiment_dependency_profile_mismatch"):
        probe.verify_dependencies()
    monkeypatch.setitem(probe.DEPENDENCY_LOCKS, probe.DEPENDENCY_PROFILE, ("colab-t4-py313.lock", "0" * 64))
    with pytest.raises(probe.ProbeError, match="dependency_lock_checksum_mismatch"):
        probe.dependency_versions()


def fake_torch(free_gib=14.56):
    return SimpleNamespace(
        float16="fake-fp16-type", __version__="2.11.0+cu130", version=SimpleNamespace(cuda="13.0"),
        cuda=SimpleNamespace(
            mem_get_info=Mock(return_value=(int(free_gib * probe.GIB), 16 * probe.GIB)),
            is_available=lambda: True, get_device_capability=lambda _: (7, 5),
            get_device_name=lambda _: "Tesla T4",
        ),
    )


def test_low_memory_blocks_before_any_model_load():
    torch = fake_torch(9.99)
    model, processor = Mock(), Mock()
    with pytest.raises(probe.ProbeError, match="insufficient_free_gpu_memory"):
        probe.load_fp16(torch, Path("not-loaded"), model, processor)
    model.from_pretrained.assert_not_called()
    processor.from_pretrained.assert_not_called()


def test_loader_is_explicit_fp16_local_sdpa_without_bf16_loader():
    torch = fake_torch()
    model, processor = Mock(), Mock()
    loaded = model.from_pretrained.return_value.to.return_value.eval.return_value
    loaded.parameters.return_value = [SimpleNamespace(is_floating_point=lambda: True, dtype=torch.float16)]
    engine = probe.load_fp16(torch, Path("snapshot"), model, processor)
    assert engine[0] is loaded
    model.from_pretrained.assert_called_once_with(
        "snapshot", dtype=torch.float16, attn_implementation="sdpa", local_files_only=True, trust_remote_code=False,
    )
    model.from_pretrained.return_value.to.assert_called_once_with("cuda:0")


def test_loader_rejects_unexpected_weight_dtype():
    model = Mock()
    model.from_pretrained.return_value.to.return_value.eval.return_value.parameters.return_value = [
        SimpleNamespace(is_floating_point=lambda: True, dtype="fake-bf16-type")]
    with pytest.raises(probe.ProbeError, match="model_parameter_dtype_mismatch"):
        probe.load_fp16(fake_torch(), Path("snapshot"), model, Mock())


@pytest.mark.parametrize("change,code", [
    ("python", "expected_colab_python_313"), ("torch", "colab_torch_profile_changed"),
    ("vision", "colab_torchvision_profile_mismatch"), ("memory", "insufficient_free_gpu_memory"),
])
def test_runtime_mismatch_stops_before_kernel_or_model(change, code):
    torch = fake_torch(9 if change == "memory" else 14.56)
    vision = SimpleNamespace(__version__="0.26.0+cu130", version=SimpleNamespace(cuda=13000))
    if change == "torch":
        torch.__version__ = "2.9.1+cu129"
    if change == "vision":
        vision.__version__ = "0.24.1+cu129"
    with pytest.raises(probe.ProbeError, match=code):
        probe.preflight(torch, vision, (3, 12) if change == "python" else (3, 13))


def test_candidate_is_explicit_and_checks_loaded_native_wheels():
    profile = probe.CANDIDATE_DEPENDENCY_PROFILE
    versions = probe.dependency_versions(profile)
    assert len(versions) == 64 and versions["transformers"] == "5.10.1"
    torch = fake_torch(9.99)
    vision = SimpleNamespace(__version__="0.28.0+cu130", version=SimpleNamespace(cuda=13000))
    with pytest.raises(probe.ProbeError, match="colab_torch_profile_changed"):
        probe.preflight(torch, vision, (3, 13), dependency_profile=profile)
    torch.__version__ = "2.13.0+cu130"
    vision.__version__ = "0.28.0+cu129"
    with pytest.raises(probe.ProbeError, match="colab_torchvision_profile_mismatch"):
        probe.preflight(torch, vision, (3, 13), dependency_profile=profile)
    vision.__version__ = "0.28.0+cu130"
    with pytest.raises(probe.ProbeError, match="insufficient_free_gpu_memory"):
        probe.preflight(torch, vision, (3, 13), dependency_profile=profile)


def test_candidate_cli_checks_all_pins_before_importing_native_code(monkeypatch, capsys):
    profile = probe.CANDIDATE_DEPENDENCY_PROFILE
    versions = probe.dependency_versions(profile)
    runtime = Mock()
    monkeypatch.setattr(probe, "runtime_modules", runtime)
    monkeypatch.setattr(sys, "argv", ["probe", "--preflight", "--dependency-profile", profile])
    monkeypatch.setattr(probe.importlib.metadata, "version",
                        lambda name: "unreviewed" if name == "triton" else versions[name])
    with pytest.raises(SystemExit) as failure:
        probe.main()
    assert failure.value.code == 1
    runtime.assert_not_called()
    assert json.loads(capsys.readouterr().out)["code"] == "experiment_dependency_profile_mismatch"


@pytest.mark.parametrize("value", [np.full((1, 2048), np.nan), np.zeros((1, 2048)), np.ones((1, 4)), np.ones((2, 2048))])
def test_nonfinite_zero_or_wrong_dimension_cannot_be_reported_as_real_embeddings(value):
    with pytest.raises(probe.ProbeError):
        probe.checked(value)


def test_existing_image_and_query_implementations_are_inherited():
    assert probe.ColabFP16Embedder.images is probe.OfficialPixelRAGEmbedder.images
    assert probe.ColabFP16Embedder.query is probe.OfficialPixelRAGEmbedder.query


def test_invalid_snapshot_stops_before_loading_upstream(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "verify_upstream", Mock(side_effect=AssertionError("must not load")))
    settings = probe.Settings(model_path=str(tmp_path / probe.model_pin()["revision"]), model_revision=probe.model_pin()["revision"])
    with pytest.raises(probe.SnapshotError):
        probe.ColabFP16Embedder(settings)._load()
    probe.verify_upstream.assert_not_called()


def test_notebook_is_clean_and_all_cells_compile_offline():
    validation_spec = importlib.util.spec_from_file_location("colab_validation", ROOT / "scripts/validate-colab-notebook.py")
    module = importlib.util.module_from_spec(validation_spec)
    validation_spec.loader.exec_module(module)
    result = module.validate(ROOT)
    assert result["outputs_empty"] and not result["executed_gpu_cells"]


@pytest.mark.parametrize("bad", [None, "traversal", "secret", "symlink"])
def test_notebook_source_bundle_validates_before_extracting(tmp_path, monkeypatch, bad):
    notebook = json.loads((ROOT / "notebooks/pixelrag_colab_t4.ipynb").read_text())
    source = next("".join(cell["source"]) for cell in notebook["cells"]
                  if cell["cell_type"] == "code" and "with zipfile.ZipFile" in "".join(cell["source"]))
    source = source.replace('Path("/content/pixelrag-colab-retrieval-src")', 'Path(SOURCE_DIR)')
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("notebooks/colab_t4.py", "# trusted source fixture, never executed")
        archive.writestr("notebooks/colab_retrieval.py", "# trusted retrieval fixture, never executed")
        archive.writestr("notebooks/deps/colab-t4-py313.lock", "# fixture")
        archive.writestr("services/ai/requirements-build.lock", "# fixture")
        archive.writestr("services/ai/src/pixelrag_ai/model-pin.json", json.dumps(probe.model_pin()))
        if bad == "traversal":
            archive.writestr("services/ai/src/pixelrag_ai/../../escape.py", "unsafe")
        elif bad == "secret":
            archive.writestr("services/ai/src/pixelrag_ai/.env", "never extract")
        elif bad == "symlink":
            info = zipfile.ZipInfo("services/ai/src/pixelrag_ai/link")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "elsewhere")
    google, colab = ModuleType("google"), ModuleType("google.colab")
    google.__path__ = []
    colab.files = SimpleNamespace(upload=lambda: {"fixture.zip": stream.getvalue()})
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    destination = tmp_path / "source"
    if bad:
        with pytest.raises(RuntimeError):
            exec(compile(source, "notebook-source-upload", "exec"), {"SOURCE_DIR": str(destination), "json": json})
        assert not destination.exists()
    else:
        exec(compile(source, "notebook-source-upload", "exec"), {"SOURCE_DIR": str(destination), "json": json})
        assert (destination / "notebooks/colab_t4.py").is_file()


def test_real_pdf_render_preserves_selected_page_without_gpu(tmp_path):
    from test_engine import pdf_bytes
    source = tmp_path / "parser-fixture.pdf"
    source.write_bytes(pdf_bytes())
    selected, provenance = probe.page_image(source, tmp_path / "scratch", 2)
    assert selected.name == "page-2.png"
    assert provenance["pdf_page_number"] == 2 and provenance["pdf_page_count"] == 2
    assert len(provenance["image_sha256"]) == 64


@pytest.mark.parametrize("change", ["torch", "version", "unhashed"])
def test_isolated_profile_cannot_replace_cuda_or_drift_from_reviewed_versions(tmp_path, change):
    validation_spec = importlib.util.spec_from_file_location("profile_validation", ROOT / "scripts/validate-colab-notebook.py")
    module = importlib.util.module_from_spec(validation_spec)
    validation_spec.loader.exec_module(module)
    for relative in ("notebooks/deps/colab-t4-py313.lock", "services/ai/uv.lock", "services/ai/requirements-gpu.lock"):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    target = tmp_path / "notebooks/deps/colab-t4-py313.lock"
    raw = target.read_text()
    if change == "torch":
        raw += "torch==2.11.0+cu130 --hash=sha256:" + "0" * 64 + "\n"
    elif change == "version":
        raw = raw.replace("numpy==2.2.6", "numpy==2.2.5")
    else:
        raw += "unhashed-package==1.0\n"
    target.write_text(raw)
    with pytest.raises(AssertionError):
        module.validate_profile(tmp_path)


@pytest.mark.parametrize("mismatch", [False, True])
def test_notebook_reuses_only_matching_isolated_dependencies_without_pip(tmp_path, monkeypatch, mismatch):
    import re
    notebook = json.loads((ROOT / "notebooks/pixelrag_colab_t4.ipynb").read_text())
    source = next("".join(cell["source"]) for cell in notebook["cells"]
                  if cell["cell_type"] == "code" and "from importlib.metadata import distributions" in "".join(cell["source"]))
    source = source.replace('Path("/content/pixelrag-colab-deps-v2")', 'Path(DEPS_DIR)')
    versions = {}
    for relative in ("notebooks/deps/colab-t4-py313.lock", "services/ai/requirements-build.lock"):
        versions.update(re.findall(r"(?m)^([A-Za-z0-9_-]+)==([^\s]+)", (ROOT / relative).read_text()))
    if mismatch:
        versions["numpy"] = "wrong"
    distributions = [SimpleNamespace(metadata={"Name": name}, version=value) for name, value in versions.items()]
    monkeypatch.setattr(importlib.metadata, "distributions", lambda **_: distributions)
    calls = []
    monkeypatch.setattr(probe.subprocess, "run", lambda command, **kwargs: calls.append(command))
    directory = tmp_path / "existing-deps"
    directory.mkdir()
    namespace = {"Path": Path, "ROOT": ROOT, "sys": sys, "DEPS_DIR": str(directory)}
    if mismatch:
        with pytest.raises(RuntimeError, match="dependencies differ"):
            exec(compile(source, "notebook-dependency-reuse", "exec"), namespace)
        assert calls == []
    else:
        exec(compile(source, "notebook-dependency-reuse", "exec"), namespace)
        assert len(calls) == 1 and calls[0][-1] == "--preflight"
        assert not any("pip" in command for command in calls)


def test_optional_private_export_preserves_prior_archive_and_excludes_original_pdf(tmp_path):
    """Archive mechanics only: these bytes are fixtures, not model artifacts."""
    notebook = json.loads((ROOT / "notebooks/pixelrag_colab_t4.ipynb").read_text())
    lines = "".join(notebook["cells"][-1]["source"]).splitlines()
    source = "\n".join(line[2:] for line in lines[1:] if line.startswith("# "))
    private = tmp_path / "private"
    output = private / "retrieval"
    (output / "pages").mkdir(parents=True)
    for name in ("retrieval.json", "evaluation.json", "index.faiss", "embeddings.npz", "pages/page-1.png"):
        (output / name).write_bytes(b"Synthetic archive mechanics fixture")
    (private / "source.bin").write_bytes(b"Private original fixture must stay outside ZIP")
    downloads = []
    namespace = {"PRIVATE": private, "RETRIEVAL_RESULT": output, "RAW_REPORT": output / "retrieval.json",
                 "EVALUATION_FILE": output / "evaluation.json", "shutil": shutil,
                 "files": SimpleNamespace(download=downloads.append)}
    exec(compile(source, "optional-private-export", "exec"), namespace)
    first = Path(namespace["RESULTS_ZIP"])
    original = first.read_bytes()
    exec(compile(source, "optional-private-export-repeat", "exec"), namespace)
    second = Path(namespace["RESULTS_ZIP"])
    assert first != second and first.read_bytes() == original
    assert first in [Path(p) for p in downloads] and second.is_file()
    with zipfile.ZipFile(second) as archive:
        names = set(archive.namelist())
        assert {"retrieval.json", "evaluation.json", "index.faiss", "embeddings.npz", "pages/page-1.png"} <= names
        assert "source.bin" not in names and all(not name.startswith("/") for name in names)
