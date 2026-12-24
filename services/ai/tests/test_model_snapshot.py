"""Artifact integrity/preparation tests, with tiny explicit transport fixtures, not inference."""

import hashlib
import io
import json
from pathlib import Path
import re
import tomllib
import sys
from types import SimpleNamespace

import pytest

from pixelrag_ai import gpu_readiness, model_snapshot
from pixelrag_ai.config import Settings, UPSTREAM_REVISION
from pixelrag_ai.embedding import OfficialPixelRAGEmbedder, read_embedding_image
from pixelrag_ai.errors import EngineError


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    config = json.dumps({
        "architectures": ["Qwen3VLForConditionalGeneration"], "model_type": "qwen3_vl",
        "text_config": {"hidden_size": 2048},
    }).encode()
    pin = {"revision": "a" * 40, "model_id": "Qwen/Qwen3-VL-Embedding-2B",
           "architecture": "Qwen3VLForConditionalGeneration", "dimension": 2048,
           "files": [{"path": "config.json", "size": len(config), "sha256": hashlib.sha256(config).hexdigest()}]}
    monkeypatch.setattr(model_snapshot, "model_pin", lambda: pin)
    path = tmp_path / pin["revision"]
    path.mkdir()
    (path / "config.json").write_bytes(config)
    return path, config, pin


def test_model_pin_is_immutable_and_has_all_runtime_artifacts():
    pin = model_snapshot.model_pin()
    assert pin["revision"] == "9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda"
    assert pin["dimension"] == 2048
    assert len(pin["files"]) == 11
    assert sum(item["size"] for item in pin["files"]) == 4_271_028_116
    for item in pin["files"]:
        assert re.fullmatch(r"[a-zA-Z0-9_.]+", item["path"])
        assert re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
        assert item["size"] > 0


def test_runtime_loader_rejects_mutated_snapshot_before_upstream_or_gpu_import(snapshot, monkeypatch):
    path, _, pin = snapshot
    (path / "config.json").write_bytes(b"modified private path fixture")
    monkeypatch.setattr("pixelrag_ai.embedding.importlib.metadata.distribution",
                        lambda *_: pytest.fail("Invalid snapshot must not reach upstream loading"))
    adapter = OfficialPixelRAGEmbedder(Settings(model_path=str(path), model_revision=pin["revision"]))
    with pytest.raises(EngineError) as error:
        adapter._load()
    assert error.value.code == "model_snapshot_invalid" and error.value.status == 503
    assert str(path) not in str(error.value) and adapter._engine is None


@pytest.mark.parametrize("extra", ["model.py", "processor_config.json", "generation_config.json",
                                   "pytorch_model.bin", "model.safetensors.index.json",
                                   "custom_generate/generate.py", ".cache/huggingface/download/config.json.metadata"])
def test_runtime_loader_rejects_unreviewed_files_before_upstream_import(snapshot, monkeypatch, extra):
    path, _, pin = snapshot
    added = path / extra
    added.parent.mkdir(parents=True, exist_ok=True)
    added.write_bytes(b"Unreviewed loader input fixture, not model code or weights.")
    monkeypatch.setattr("pixelrag_ai.embedding.importlib.metadata.distribution",
                        lambda *_: pytest.fail("Unreviewed files must never reach upstream loading"))
    adapter = OfficialPixelRAGEmbedder(Settings(model_path=str(path), model_revision=pin["revision"]))
    with pytest.raises(EngineError) as error:
        adapter._load()
    assert error.value.code == "model_snapshot_invalid" and adapter._engine is None


def test_snapshot_rejects_required_file_symlink(snapshot, tmp_path):
    path, config, _ = snapshot
    destination = tmp_path / "outside-config.json"
    destination.write_bytes(config)
    (path / "config.json").unlink()
    try:
        (path / "config.json").symlink_to(destination)
    except OSError:
        pytest.skip("Host cannot create file symlinks")
    with pytest.raises(model_snapshot.SnapshotError):
        model_snapshot.verify_snapshot(path)


def test_snapshot_rejects_junction_marked_entry_even_when_is_symlink_is_false(snapshot, monkeypatch):
    path, _, _ = snapshot
    config = path / "config.json"
    monkeypatch.setattr(Path, "is_junction", lambda value: value == config)
    assert not config.is_symlink()
    with pytest.raises(model_snapshot.SnapshotError, match="unreviewed_entry"):
        model_snapshot.verify_snapshot(path)


def test_runtime_loader_rejects_unreviewed_revision_even_when_directory_name_matches(tmp_path):
    path = tmp_path / ("b" * 40)
    path.mkdir()
    adapter = OfficialPixelRAGEmbedder(Settings(model_path=str(path), model_revision=path.name))
    with pytest.raises(EngineError) as error:
        adapter._load()
    assert error.value.code == "embedding_not_configured"


def test_runtime_loader_verifies_snapshot_once_before_first_fake_upstream_load(snapshot, monkeypatch):
    """A tiny loader-order fixture; neither real weights nor GPU inference are used."""
    path, _, pin = snapshot
    stages = []
    real_verify = model_snapshot.verify_snapshot
    def verify(value):
        result = real_verify(value)
        stages.append("snapshot_verified")
        return result
    monkeypatch.setattr(model_snapshot, "verify_snapshot", verify)
    distribution = SimpleNamespace(read_text=lambda _: json.dumps({"vcs_info": {"commit_id": UPSTREAM_REVISION}}))
    monkeypatch.setattr("pixelrag_ai.embedding.importlib.metadata.distribution", lambda _: distribution)
    marker = object()
    def load(*args):
        assert stages == ["snapshot_verified"]
        stages.append("fake_upstream_loaded")
        return marker
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True)))
    monkeypatch.setitem(sys.modules, "pixelrag_embed", SimpleNamespace(embed=SimpleNamespace(_init_direct_gpu=load)))
    adapter = OfficialPixelRAGEmbedder(Settings(model_path=str(path), model_revision=pin["revision"]))
    assert adapter._load() is marker and adapter._load() is marker
    assert stages == ["snapshot_verified", "fake_upstream_loaded"]


def test_verify_accepts_complete_snapshot_and_rejects_checksum_and_revision(snapshot):
    path, _, pin = snapshot
    assert model_snapshot.verify_snapshot(path)["verified"]
    (path / "config.json").write_text("tampered")
    with pytest.raises(model_snapshot.SnapshotError, match="checksum_mismatch"):
        model_snapshot.verify_snapshot(path)
    with pytest.raises(model_snapshot.SnapshotError, match="revision_path_mismatch"):
        model_snapshot.verify_snapshot(path.parent / "main")


def test_verify_rejects_missing_file_and_wrong_identity(snapshot):
    path, _, pin = snapshot
    (path / "config.json").unlink()
    with pytest.raises(model_snapshot.SnapshotError, match="missing_or_unsafe"):
        model_snapshot.verify_snapshot(path)
    bad_config = b'{"model_type":"wrong"}'
    (path / "config.json").write_bytes(bad_config)
    pin["files"][0].update(size=len(bad_config), sha256=hashlib.sha256(bad_config).hexdigest())
    with pytest.raises(model_snapshot.SnapshotError, match="identity_mismatch"):
        model_snapshot.verify_snapshot(path)


class Response(io.BytesIO):
    status = 200


def test_download_verifies_before_publication_and_resumes_completed_files(snapshot, monkeypatch):
    path, content, pin = snapshot
    (path / "config.json").unlink()
    calls = []

    class Opener:
        def open(self, url, timeout):
            assert url == f"https://huggingface.co/{pin['model_id']}/resolve/{pin['revision']}/config.json"
            assert timeout == 60
            calls.append(url)
            return Response(content)

    monkeypatch.setattr(model_snapshot.urllib.request, "build_opener", lambda _: Opener())
    assert model_snapshot.download_snapshot(path)["verified"]
    assert model_snapshot.download_snapshot(path)["verified"]
    assert len(calls) == 1
    assert not list(path.glob("*.part"))


@pytest.mark.parametrize("failure", ["oversize", "checksum", "stale_partial"])
def test_download_never_publishes_unverified_file(snapshot, monkeypatch, failure):
    path, content, _ = snapshot
    destination = path / "config.json"
    destination.unlink()
    partial = path / "config.json.part"
    if failure == "stale_partial":
        partial.write_bytes(b"keep")

    class Opener:
        def open(self, url, timeout):
            return Response(content + b"extra" if failure == "oversize" else b"x" * len(content))

    monkeypatch.setattr(model_snapshot.urllib.request, "build_opener", lambda _: Opener())
    with pytest.raises(model_snapshot.SnapshotError):
        model_snapshot.download_snapshot(path)
    assert not destination.exists()
    if failure == "stale_partial":
        assert partial.read_bytes() == b"keep"
    else:
        assert not partial.exists()


def test_download_rejects_https_downgrade():
    with pytest.raises(model_snapshot.SnapshotError, match="insecure_redirect"):
        model_snapshot._HTTPSRedirect().redirect_request(None, None, 302, "", {}, "http://example.com")


def test_download_does_not_replace_concurrently_created_destination(snapshot, monkeypatch):
    path, content, _ = snapshot
    destination = path / "config.json"
    destination.unlink()

    class Opener:
        def open(self, url, timeout):
            destination.write_bytes(b"keep")
            return Response(content)

    monkeypatch.setattr(model_snapshot.urllib.request, "build_opener", lambda _: Opener())
    with pytest.raises(model_snapshot.SnapshotError, match="download_failed"):
        model_snapshot.download_snapshot(path)
    assert destination.read_bytes() == b"keep"
    assert not (path / "config.json.part").exists()


def test_gpu_lock_retains_cpu_versions_and_all_packages_have_hashes():
    root = Path(__file__).resolve().parents[1]
    cpu = tomllib.loads((root / "uv.lock").read_text())["package"]
    for name in ("requirements-gpu.lock", "requirements-build.lock"):
        raw = (root / name).read_text()
        blocks = re.findall(r"(?m)^([a-zA-Z0-9_-]+)==([^\s]+) \\\n((?: +--hash=sha256:[a-f0-9]{64}(?: \\)?\n)+)", raw)
        assert len(blocks) >= (57 if "gpu" in name else 5)
        versions = {package: version for package, version, _ in blocks}
        for package in cpu:
            if package["name"] in versions:
                assert versions[package["name"]] == package["version"]
        if "gpu" in name:
            assert versions["torch"] == "2.9.1+cu129"
            assert versions["torchvision"] == "0.24.1+cu129"


def test_readiness_rejects_wrong_dependency_before_loading_model(snapshot, monkeypatch):
    path, _, _ = snapshot
    monkeypatch.setattr(gpu_readiness.importlib.metadata, "version", lambda _: "wrong")
    with pytest.raises(gpu_readiness.EngineError) as caught:
        gpu_readiness.check(path, load_model=True)
    assert caught.value.code == "embedding_dependency_mismatch"


@pytest.mark.parametrize(("filename", "transformers", "profile"), [
    ("cu130-py312.lock", "5.10.1", "cu130-py312-l4-candidate"),
    ("cu130-py312-requalification.lock", "5.25.0", "cu130-py312-l4-requalification"),
])
def test_candidate_readiness_binds_report_to_the_real_lock_and_requires_native_l4(
    snapshot, monkeypatch, tmp_path, filename, transformers, profile,
):
    model, _, _ = snapshot
    lock = Path(__file__).resolve().parents[1] / "candidates" / filename
    digest, versions = gpu_readiness._candidate_requirements(lock)
    assert versions["torch"] == "2.13.0+cu130" and versions["transformers"] == transformers
    metadata = gpu_readiness.importlib.metadata
    monkeypatch.setattr(metadata, "version", versions.__getitem__)
    monkeypatch.setattr(metadata, "distribution", lambda _: SimpleNamespace(read_text=lambda _: json.dumps({
        "vcs_info": {"commit_id": UPSTREAM_REVISION},
    })))
    monkeypatch.setattr(gpu_readiness, "sys", SimpleNamespace(platform="linux", version_info=(3, 12, 16)))
    monkeypatch.setattr(gpu_readiness.platform, "machine", lambda: "x86_64")
    probes, kernels = [], []
    cuda = SimpleNamespace(is_available=lambda: True, get_device_capability=lambda _: (8, 9),
                           get_device_name=lambda _: "NVIDIA L4",
                           mem_get_info=lambda _: (21_000_000_000, 24_000_000_000),
                           reset_peak_memory_stats=lambda _: None, synchronize=lambda _: None,
                           max_memory_allocated=lambda _: 4_000_000_000,
                           max_memory_reserved=lambda _: 5_000_000_000,
                           is_bf16_supported=lambda *, including_emulation: probes.append(including_emulation) or True)
    torch = SimpleNamespace(version=SimpleNamespace(cuda="13.0"), cuda=cuda)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(gpu_readiness, "_l4_kernel", kernels.append)
    report = gpu_readiness.check(model, candidate_lock=lock)
    assert probes == [False]
    assert kernels == [torch] and report["bf16_kernel_verified"] is True
    assert report["dependency_lock_sha256"] == digest == hashlib.sha256(lock.read_bytes()).hexdigest()
    assert report["profile"] == profile and report["compute_capability"] == [8, 9]
    assert report["model_loaded"] is report["image_query_smoke"] is False
    assert report["free_before_model_bytes"] == 21_000_000_000
    assert report["total_device_bytes"] == 24_000_000_000
    assert report["timings_seconds"] == {} and "peak_model_allocated_bytes" not in report

    import numpy as np
    from PIL import Image

    vector = np.zeros((1, 2048), dtype=np.float32)
    vector[0, 0] = 1
    embedding = SimpleNamespace(_load=lambda: None, images=lambda _: vector, query=lambda _: vector)
    monkeypatch.setattr(gpu_readiness, "OfficialPixelRAGEmbedder", lambda _: embedding)
    image = tmp_path / "synthetic.png"
    Image.new("RGB", (2, 2)).save(image)
    smoke = gpu_readiness.check(model, candidate_lock=lock, image=image)
    assert smoke["model_loaded"] is smoke["image_query_smoke"] is True
    assert set(smoke["timings_seconds"]) == {"model_load", "image_embedding", "query_embedding"}
    assert all(seconds >= 0 for seconds in smoke["timings_seconds"].values())
    assert smoke["peak_model_allocated_bytes"] == 4_000_000_000
    assert smoke["peak_model_reserved_bytes"] == 5_000_000_000

    cuda.get_device_name = lambda _: "Different Ada GPU"
    with pytest.raises(EngineError) as caught:
        gpu_readiness.check(model, candidate_lock=lock)
    assert caught.value.code == "gpu_target_mismatch"
    cuda.get_device_capability = lambda _: (7, 5)
    with pytest.raises(EngineError) as caught:
        gpu_readiness.check(model, candidate_lock=lock)
    assert caught.value.code == "gpu_unavailable"

    monkeypatch.setattr(metadata, "version", lambda name: "wrong" if name == "transformers" else versions[name])
    with pytest.raises(EngineError) as caught:
        gpu_readiness.check(model, candidate_lock=lock)
    assert caught.value.code == "embedding_dependency_mismatch"


@pytest.mark.parametrize("correct", [True, False])
def test_native_bf16_probe_executes_and_checks_a_small_kernel(correct):
    from contextlib import nullcontext

    class Tensor:
        dtype = "bf16"

        def __matmul__(self, other):
            assert other is self
            return self

        def __eq__(self, expected):
            assert expected == 16
            return SimpleNamespace(all=lambda: SimpleNamespace(item=lambda: correct))

    def ones(shape, *, device, dtype):
        assert (shape, device, dtype) == ((16, 16), "cuda:0", "bf16")
        return Tensor()

    synced = []
    torch = SimpleNamespace(inference_mode=nullcontext, ones=ones, bfloat16="bf16",
                            cuda=SimpleNamespace(synchronize=synced.append))
    if correct:
        gpu_readiness._l4_kernel(torch)
        assert synced == [0]
    else:
        with pytest.raises(EngineError) as caught:
            gpu_readiness._l4_kernel(torch)
        assert caught.value.code == "bf16_kernel_failed" and synced == []


def test_candidate_readiness_rejects_modified_lock(tmp_path):
    lock = tmp_path / "candidate.lock"
    lock.write_bytes(b"torch==2.13.0+cu130\n")
    with pytest.raises(EngineError) as caught:
        gpu_readiness._candidate_requirements(lock)
    assert caught.value.code == "invalid_candidate_lock"


@pytest.mark.parametrize("fmt,mode", [("PNG", "RGB"), ("JPEG", "CMYK")])
def test_embedding_raster_preserves_supported_image_inputs(tmp_path, fmt, mode):
    from PIL import Image

    image = tmp_path / "image"
    with Image.new(mode, (3, 2)) as source:
        source.save(image, format=fmt)
    with read_embedding_image(image, 6) as decoded:
        assert decoded.mode == "RGB" and decoded.size == (3, 2)
    with pytest.raises(EngineError, match="bounded") as caught:
        read_embedding_image(image, 5)
    assert caught.value.code == "invalid_embedding_image"


@pytest.mark.parametrize("case", ["tiff", "integer_png", "animated_png", "invalid_bytes"])
def test_invalid_embedding_raster_rejected_before_gpu_readiness(tmp_path, monkeypatch, case):
    from PIL import Image

    image = tmp_path / "image.png"
    if case == "invalid_bytes":
        image.write_bytes(b"not a raster")
    elif case == "animated_png":
        with Image.new("RGB", (3, 2)) as first, Image.new("RGB", (3, 2), "white") as second:
            first.save(image, save_all=True, append_images=[second])
    else:
        mode, fmt = ("RGB", "TIFF") if case == "tiff" else ("I;16", "PNG")
        with Image.new(mode, (3, 2)) as source:
            source.save(image, format=fmt)
    with pytest.raises(EngineError) as caught:
        read_embedding_image(image, 6)
    assert caught.value.code == "invalid_embedding_image"

    def unexpected_load(*_):
        pytest.fail("An invalid image must fail before model or GPU work")

    monkeypatch.setattr(gpu_readiness, "verify_snapshot", unexpected_load)
    with pytest.raises(EngineError) as caught:
        gpu_readiness.check(tmp_path / "model", image=image)
    assert caught.value.code == "invalid_smoke_image"
