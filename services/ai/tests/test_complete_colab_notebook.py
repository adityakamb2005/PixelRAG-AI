"""Offline checks for the complete Colab workflow. Fixture stages never use a GPU."""

import importlib.util
import json
from io import BytesIO
from pathlib import Path
import stat
import sys
from types import ModuleType, SimpleNamespace
from zipfile import ZipFile, ZipInfo

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def notebook():
    path = ROOT / "notebooks/pixelrag_complete_gpu_validation.ipynb"
    book = json.loads(path.read_text(encoding="utf-8"))
    assert (book["nbformat"], book["nbformat_minor"]) == (4, 5)
    assert [cell["cell_type"] for cell in book["cells"]] == ["markdown", "code"]
    assert len({cell["id"] for cell in book["cells"]}) == 2
    code = book["cells"][1]
    assert code["execution_count"] is None and code["outputs"] == []
    namespace = {"__name__": "offline_test"}
    exec(compile("".join(code["source"]), str(path), "exec"), namespace)
    return namespace


def zip_bytes(files):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


def test_source_archive_reproduces_the_pinned_checksum_and_lock(notebook):
    spec = importlib.util.spec_from_file_location("bundle_builder", ROOT / "scripts/prepare-complete-colab.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    source = builder.source_archive()
    assert notebook["sha"](source) == notebook["BUNDLE_DIGESTS"]["source.zip"]
    files = notebook["archive_members"](source, notebook["MAX_SOURCE"], 24)
    assert set(files) == set(builder.SOURCE_FILES)
    assert notebook["sha"](files[notebook["LOCK"]]) == notebook["LOCK_SHA"]


@pytest.mark.parametrize("name", ["../outside", "nested//file", "dir\\file", "/outside", "link"])
def test_archive_rejects_escape_or_symlink(notebook, name):
    record = ZipInfo(name.replace("\\", "-"))
    if name == "link":
        record.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(notebook["ValidationStopped"], match="unsafe_archive_member"):
        data = zip_bytes({record: b"placeholder"})
        if "\\" in name:
            data = data.replace(record.filename.encode("ascii"), name.encode("ascii"))
        notebook["archive_members"](data, 4096, 2)


def test_checksum_failure_writes_no_extracted_files(notebook, tmp_path):
    files = {name: b"substituted data" for name in notebook["BUNDLE_DIGESTS"]}
    with pytest.raises(notebook["ValidationStopped"], match="input_or_source_checksum_mismatch"):
        notebook["unpack_bundle"](zip_bytes(files), tmp_path)
    assert not (tmp_path / "source").exists()


def test_child_environment_omits_session_secrets_and_overrides(notebook, tmp_path, monkeypatch):
    for name in ("HF_TOKEN", "GOOGLE_API_KEY", "PIP_EXTRA_INDEX_URL", "PYTHONPATH", "UV_DEFAULT_INDEX"):
        monkeypatch.setenv(name, "fixture")
    env = notebook["environment"](tmp_path)
    assert "fixture" not in env.values()
    assert env["HF_HUB_DISABLE_IMPLICIT_TOKEN"] == "1" and env["TMPDIR"] == str(tmp_path)


@pytest.mark.parametrize("cached", [False, True])
def test_hardware_uses_cuda_even_without_git_or_nvidia_smi(notebook, tmp_path, monkeypatch, cached):
    monkeypatch.setitem(notebook, "runtime_host", lambda diagnostics: {"python": "3.13.16"})
    monkeypatch.setattr(notebook["shutil"], "which", lambda *_, **__: None)
    observed = []

    def torch_hardware(workspace, env, diagnostics, *, candidate):
        observed.append((env, candidate))
        return {"gpu": "Tesla T4", "capability": "7.5", "free_gpu_mib": 14900, "total_gpu_mib": 15360}

    monkeypatch.setitem(notebook, "torch_hardware", torch_hardware)
    environment = {"PATH": "/usr/bin", "PYTHONPATH": "/content/verified/candidate"} if cached else None
    diagnostics = {}
    assert notebook["hardware"](tmp_path, diagnostics, env=environment)["free_gpu_mib"] == 14900
    assert diagnostics["gpu_probe_method"] == ("cached_torch" if cached else "runtime_torch")
    assert diagnostics["git_available"] is False and diagnostics["nvidia_smi_available"] is False
    assert observed[0][0].get("PYTHONPATH") == observed[0][1] == (environment["PYTHONPATH"] if cached else None)
    with pytest.raises(notebook["ValidationStopped"], match="colab_git_unavailable_for_install"):
        notebook["install"](tmp_path, tmp_path, {"PATH": "/bin"})


def test_failed_nvidia_smi_uses_torch_and_records_safe_failure(notebook, tmp_path, monkeypatch):
    monkeypatch.setitem(notebook, "runtime_host", lambda _: {})
    monkeypatch.setattr(notebook["shutil"], "which", lambda name, **_: f"/usr/bin/{name}")

    def unavailable(*_):
        raise notebook["ValidationStopped"]("nvidia_smi_process_unavailable")

    monkeypatch.setitem(notebook, "nvidia_hardware", unavailable)
    monkeypatch.setitem(notebook, "torch_hardware", lambda *_, **__: {"gpu": "CPU"})
    diagnostics = {}
    with pytest.raises(notebook["ValidationStopped"], match="requires_t4_gpu"):
        notebook["hardware"](tmp_path, diagnostics)
    assert diagnostics["nvidia_smi_failure_code"] == "nvidia_smi_process_unavailable"
    assert diagnostics["gpu_probe_method"] == "runtime_torch"


def test_missing_content_is_reported_separately_from_cuda(notebook, tmp_path, monkeypatch):
    monkeypatch.setitem(notebook, "CONTENT", tmp_path / "missing")
    monkeypatch.setitem(notebook, "sys", SimpleNamespace(platform="linux", version_info=(3, 13)))
    monkeypatch.setattr(notebook["platform"], "machine", lambda: "x86_64")
    diagnostics = {}
    with pytest.raises(notebook["ValidationStopped"], match="colab_content_missing_or_unsafe"):
        notebook["runtime_host"](diagnostics)
    assert diagnostics == {"content_available": False, "platform_supported": True}


@pytest.mark.parametrize("devices", [0, 1, 2])
def test_isolated_cuda_probe_reports_real_check_outcomes(notebook, tmp_path, devices):
    package = tmp_path / "fixture_package"
    package.mkdir()
    (package / "torch.py").write_text(f"""
from types import SimpleNamespace
cuda = SimpleNamespace(is_available=lambda: {devices} > 0, device_count=lambda: {devices},
    mem_get_info=lambda _: (14900 * 1048576, 15360 * 1048576), get_device_name=lambda _: 'Tesla T4',
    get_device_capability=lambda _: (7, 5))
""", encoding="ascii")
    env = {**notebook["environment"](tmp_path), "PYTHONPATH": str(package)}
    diagnostics = {}
    if devices == 1:
        assert notebook["torch_hardware"](tmp_path, env, diagnostics, candidate=str(package))["capability"] == "7.5"
        different_workspace = tmp_path / "wrong-cache"
        different_workspace.mkdir()
        with pytest.raises(notebook["ValidationStopped"], match="hardware_probe_cached_torch_origin_mismatch"):
            notebook["torch_hardware"](different_workspace, env, {}, candidate=str(different_workspace))
    else:
        code = "cuda_unavailable" if devices == 0 else "requires_one_t4_gpu"
        with pytest.raises(notebook["ValidationStopped"], match=f"hardware_probe_{code}"):
            notebook["torch_hardware"](tmp_path, env, diagnostics)


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def smoke_receipt(notebook):
    return {
        "completed": True, "model_revision": notebook["EMBED_REVISION"],
        "dependency_profile": {"id": notebook["PROFILE"], "lock_sha256": notebook["LOCK_SHA"]},
        "torch": "2.13.0+cu130", "torchvision": "0.28.0+cu130", "cuda": "13.0", "selected_dtype": "float16",
        "snapshot_checksums_verified": True, "faiss_roundtrip": True,
        "image_shape": [1, 2048], "text_shape": [1, 2048],
        "input": {"pdf_page_number": 7,
                  "input_sha256": notebook["BUNDLE_DIGESTS"]["inputs/advanced-trees.pdf"],
                  "image_sha256": notebook["BUNDLE_DIGESTS"]["inputs/pages/page-7.png"]},
    }


def test_recovery_reuses_only_matching_prior_smoke_archive(notebook, tmp_path, monkeypatch):
    monkeypatch.setitem(notebook, "CONTENT", tmp_path)
    prior = tmp_path / "pixelrag-gpu-lhkx6d52"
    prior.mkdir()
    source = {"inputs_verified": True, "page_number": 7, "rank": 1}
    archive = prior / f"pixelrag-complete-gpu-results-{prior.name}.zip"
    data = zip_bytes({
        "run.json": json.dumps({"profile": notebook["PROFILE"], "lock_sha256": notebook["LOCK_SHA"],
                                 "source": source, "input_bundle_sha256": "fixture"}),
        "smoke/report.json": json.dumps(smoke_receipt(notebook)),
        "smoke/embeddings.npz": b"fixture",
    })
    archive.write_bytes(data)
    monkeypatch.setitem(notebook, "REUSE_SMOKE_ARCHIVE_SHA", notebook["sha"](data))
    workspace = tmp_path / "recovered"
    workspace.mkdir()
    assert notebook["copy_prior_smoke"](str(prior), workspace, "fixture", source) == prior.name
    assert (workspace / "smoke/embeddings.npz").read_bytes() == b"fixture"
    with pytest.raises(notebook["ValidationStopped"], match="prior_smoke_receipt_mismatch"):
        notebook["copy_prior_smoke"](str(prior), workspace, "different", source)
    archive.write_bytes(data + b"modified")
    with pytest.raises(notebook["ValidationStopped"], match="prior_smoke_checksum_mismatch"):
        notebook["copy_prior_smoke"](str(prior), workspace, "fixture", source)


def test_preflight_accepts_a_single_pretty_receipt_with_library_stdout(notebook, tmp_path):
    env = notebook["environment"](tmp_path)
    path = notebook["run"](tmp_path, "preflight", [sys.executable, "-c", """
import json, sys
print("Library diagnostic before the JSON receipt")
print(json.dumps({"selected_dtype":"float16","nested":{"verified":True}}, indent=2))
print("Library message printed at shutdown")
print("Native import warning", file=sys.stderr)
"""], env, 15)
    with pytest.raises(json.JSONDecodeError):
        json.loads(path.read_bytes())
    diagnostics = {}
    assert notebook["stdout_receipt"](path, diagnostics)["nested"]["verified"] is True
    assert diagnostics["preflight"]["status"] == "mixed_stdout"
    assert diagnostics["preflight"]["non_json_lines"] == 2
    assert "warning" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(("stdout", "code"), [
    ("diagnostic only", "child_stdout_receipt_missing"),
    ('note\n{"open":', "malformed_child_stdout_receipt"),
    ('{"one":true}\n{"two":true}', "ambiguous_child_stdout_receipt"),
    ('{"one":true}{"two":true}', "malformed_child_stdout_receipt"),
    ("", "child_stdout_empty_or_oversized"),
])
def test_child_receipt_fails_closed_for_missing_malformed_or_ambiguous_stdout(notebook, tmp_path, stdout, code):
    path = tmp_path / "preflight.stdout"
    path.write_text(stdout, encoding="utf-8")
    diagnostics = {}
    with pytest.raises(notebook["ValidationStopped"], match=code):
        notebook["stdout_receipt"](path, diagnostics)
    assert diagnostics["preflight"]["status"] in ("unreadable", "ambiguous", "malformed")


def test_resume_rejects_paths_outside_the_workflow_and_missing_installs(notebook, tmp_path, monkeypatch):
    monkeypatch.setitem(notebook, "CONTENT", tmp_path)
    with pytest.raises(notebook["ValidationStopped"], match="resume_workspace_path_invalid"):
        notebook["previous_workspace"](str(tmp_path / "outside" / "pixelrag-gpu-clr4b95d"))
    prior = tmp_path / "pixelrag-gpu-clr4b95d"
    prior.mkdir()
    with pytest.raises(notebook["ValidationStopped"], match="resume_workspace_missing"):
        notebook["previous_workspace"](str(prior))


def test_child_failure_never_returns_a_followable_success_receipt(notebook, tmp_path):
    env = notebook["environment"](tmp_path)
    with pytest.raises(notebook["ValidationStopped"], match="preflight_exit_2"):
        notebook["run"](tmp_path, "preflight", [sys.executable, "-c",
            "print('{\"completed\":true}'); raise SystemExit(2)"], env, 15)


@pytest.mark.parametrize("fail_smoke", [False, True])
@pytest.mark.parametrize("resume", [False, True])
def test_run_all_orders_stages_and_packages_only_private_results(notebook, tmp_path, monkeypatch, fail_smoke, resume):
    root = tmp_path / "source"
    root.mkdir()
    downloaded = []
    colab = ModuleType("google.colab")
    colab.files = ModuleType("google.colab.files")
    def upload(path):
        assert not resume, "recovery must not re-upload"
        Path(path).write_bytes(b"synthetic upload")
    colab.files.upload_file = upload
    colab.files.download = lambda path: downloaded.append(Path(path))
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    monkeypatch.setitem(notebook, "CONTENT", tmp_path)
    monkeypatch.setitem(notebook, "hardware", lambda *_, **__: {"fixture": True})
    monkeypatch.setitem(notebook, "runtime_host", lambda _: {})
    monkeypatch.setitem(notebook, "unpack_bundle", lambda *_: root)
    def install(*args):
        assert not resume, "recovery must not reinstall"
        return {}
    monkeypatch.setitem(notebook, "install", install)
    monkeypatch.setitem(notebook, "model_snapshot", lambda *args, **kwargs: root)
    stages = []
    prior = tmp_path / "pixelrag-gpu-clr4b95d"
    if resume:
        (prior / "candidate").mkdir(parents=True)
        (prior / "upstream").mkdir()
        (prior / "upload.zip").write_bytes(b"synthetic upload")
        (prior / "preflight.stdout").write_text('Library banner\n{"previous_fixture": true}', encoding="utf-8")

    def run(workspace, label, command, env, timeout):
        assert "HF_HUB_OFFLINE" in env and timeout > 0
        stages.append(label)
        if label == "preflight":
            return write_json(workspace / "preflight.json", {
                "dependency_profile": {"id": notebook["PROFILE"], "lock_sha256": notebook["LOCK_SHA"]},
                "selected_dtype": "float16",
            })
        if label == "source_verification":
            return write_json(workspace / "source-check.json", {"inputs_verified": True, "page_number": 7, "rank": 1})
        if label == "embedding_smoke":
            output = workspace / "smoke"
            output.mkdir()
            if fail_smoke:
                raise notebook["ValidationStopped"]("fixture_smoke_failed")
            (output / "embeddings.npz").write_bytes(b"fixture, not vectors")
            return write_json(output / "report.json", smoke_receipt(notebook))
        if label in notebook["VARIANTS"]:
            output = workspace / label
            output.mkdir()
            return write_json(output / "generation.json", {"synthetic": label})
        variant = label.removeprefix("verify-")
        digest = notebook["sha"]((workspace / variant / "generation.json").read_bytes())
        output = root / ".local/evaluation/receipts" / digest
        output.mkdir(parents=True)
        write_json(output / "verification.json", {"synthetic": True})
        return write_json(workspace / f"{label}.json", {"verified": True})

    monkeypatch.setitem(notebook, "run", run)
    selected = str(prior) if resume else ""
    if fail_smoke:
        with pytest.raises(notebook["ValidationStopped"], match="fixture_smoke_failed"):
            notebook["main"](selected)
    else:
        notebook["main"](selected)
    assert stages[:3] == ["preflight", "source_verification", "embedding_smoke"]
    expected = [item for variant in notebook["VARIANTS"] for item in (variant, f"verify-{variant}")]
    assert stages[3:] == ([] if fail_smoke else expected)
    assert len(downloaded) == 1
    with ZipFile(downloaded[0]) as archive:
        receipt = json.loads(archive.read("run.json"))
        assert receipt["status"] == ("stopped" if fail_smoke else "completed")
        assert receipt["semantic_correctness_verified"] is False
        if resume:
            assert receipt["resumed_from"] == prior.name
            assert receipt["previous_preflight_stdout"]["status"] == "mixed_stdout"
            assert "Library banner" not in json.dumps(receipt)
        else:
            assert "resumed_from" not in receipt
        assert len(archive.namelist()) == (1 if fail_smoke else 7)
