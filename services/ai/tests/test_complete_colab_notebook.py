"""Offline checks for the complete Colab workflow. Fixture stages never use a GPU."""

import importlib.util
import json
from io import BytesIO
from pathlib import Path
import stat
import sys
from types import ModuleType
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


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


@pytest.mark.parametrize("fail_smoke", [False, True])
def test_run_all_orders_stages_and_packages_only_private_results(notebook, tmp_path, monkeypatch, fail_smoke):
    root = tmp_path / "source"
    root.mkdir()
    downloaded = []
    colab = ModuleType("google.colab")
    colab.files = ModuleType("google.colab.files")
    colab.files.upload_file = lambda path: Path(path).write_bytes(b"synthetic upload")
    colab.files.download = lambda path: downloaded.append(Path(path))
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    monkeypatch.setitem(notebook, "CONTENT", tmp_path)
    monkeypatch.setitem(notebook, "hardware", lambda: {"fixture": True})
    monkeypatch.setitem(notebook, "unpack_bundle", lambda *_: root)
    monkeypatch.setitem(notebook, "install", lambda *args: {})
    monkeypatch.setitem(notebook, "model_snapshot", lambda *args, **kwargs: root)
    stages = []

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
            return write_json(output / "report.json", {
                "completed": True, "model_revision": notebook["EMBED_REVISION"],
                "snapshot_checksums_verified": True, "faiss_roundtrip": True,
                "image_shape": [1, 2048], "text_shape": [1, 2048],
                "input": {"pdf_page_number": 7,
                          "input_sha256": notebook["BUNDLE_DIGESTS"]["inputs/advanced-trees.pdf"],
                          "image_sha256": notebook["BUNDLE_DIGESTS"]["inputs/pages/page-7.png"]},
            })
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
    if fail_smoke:
        with pytest.raises(notebook["ValidationStopped"], match="fixture_smoke_failed"):
            notebook["main"]()
    else:
        notebook["main"]()
    assert stages[:3] == ["preflight", "source_verification", "embedding_smoke"]
    expected = [item for variant in notebook["VARIANTS"] for item in (variant, f"verify-{variant}")]
    assert stages[3:] == ([] if fail_smoke else expected)
    assert len(downloaded) == 1
    with ZipFile(downloaded[0]) as archive:
        receipt = json.loads(archive.read("run.json"))
        assert receipt["status"] == ("stopped" if fail_smoke else "completed")
        assert receipt["semantic_correctness_verified"] is False
        assert len(archive.namelist()) == (1 if fail_smoke else 7)
