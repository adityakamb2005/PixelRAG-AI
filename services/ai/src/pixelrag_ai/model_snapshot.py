"""Explicit preparation of the reviewed public model snapshot; no implicit downloads."""

import argparse
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request


class SnapshotError(ValueError):
    """Safe error codes suitable for deployment output."""


def model_pin() -> dict:
    return json.loads(files("pixelrag_ai").joinpath("model-pin.json").read_text(encoding="utf-8"))


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _root(path: Path, pin: dict) -> Path:
    if _is_link(path) or path.resolve().name != pin["revision"]:
        raise SnapshotError("snapshot_revision_path_mismatch")
    return path.resolve()


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_file(root: Path, item: dict) -> None:
    path = root / item["path"]
    if _is_link(path) or not path.is_file():
        raise SnapshotError("snapshot_file_missing_or_unsafe")
    if path.stat().st_size != item["size"] or _digest(path) != item["sha256"]:
        raise SnapshotError("snapshot_checksum_mismatch")


def _verify_file_set(root: Path, pin: dict, *, allow_hub_cache: bool = False) -> None:
    """Reject files the native loader could discover outside the reviewed manifest.

    Production snapshots use the flat downloader below. Interactive Hub downloads
    may explicitly retain only bounded bookkeeping, never extra model/config/code
    files or partial weight downloads. Metadata is not a model-loading authority.
    """
    expected = {item["path"] for item in pin["files"]}
    if len(expected) != len(pin["files"]) or any(re.fullmatch(r"[A-Za-z0-9_.-]+", name) is None for name in expected):
        raise SnapshotError("snapshot_invalid_file_manifest")

    def regular(path: Path, *, metadata: bool = False) -> None:
        if _is_link(path) or not path.is_file() or (metadata and path.stat().st_size > 4096):
            raise SnapshotError("snapshot_unreviewed_entry")

    def directory(path: Path) -> None:
        if _is_link(path) or not path.is_dir():
            raise SnapshotError("snapshot_unreviewed_entry")

    directory(root)
    for path in root.iterdir():
        if path.name in expected:
            regular(path)
        elif allow_hub_cache and path.name == ".cache":
            directory(path)
            for cache in path.iterdir():
                if cache.name != "huggingface":
                    raise SnapshotError("snapshot_unreviewed_entry")
                directory(cache)
                for entry in cache.iterdir():
                    if entry.name == ".gitignore":
                        regular(entry, metadata=True)
                    elif entry.name == "download":
                        directory(entry)
                        allowed = {name + suffix for name in expected for suffix in (".metadata", ".lock")}
                        for metadata in entry.iterdir():
                            if metadata.name not in allowed:
                                raise SnapshotError("snapshot_unreviewed_entry")
                            regular(metadata, metadata=True)
                    else:
                        raise SnapshotError("snapshot_unreviewed_entry")
        else:
            raise SnapshotError("snapshot_unreviewed_entry")


def verify_snapshot(path: Path) -> dict:
    pin = model_pin()
    root = _root(path, pin)
    _verify_file_set(root, pin)
    for item in pin["files"]:
        _verify_file(root, item)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    if (
        config.get("architectures") != [pin["architecture"]]
        or config.get("model_type") != "qwen3_vl"
        or config.get("text_config", {}).get("hidden_size") != pin["dimension"]
        or config.get("auto_map")
    ):
        raise SnapshotError("snapshot_model_identity_mismatch")
    return {"revision": pin["revision"], "files": len(pin["files"]), "verified": True}


class _HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise SnapshotError("snapshot_insecure_redirect")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def prepare_pinned_files(
    path: Path, pin: dict, *, reuse_from: Path | None = None
) -> tuple[Path, int]:
    """Create a flat snapshot, copying only checksum-verified files from an older cache."""
    root = _root(path, pin)
    if reuse_from is not None:
        reuse_from = _root(reuse_from, pin)
        if not reuse_from.is_dir() or reuse_from == root:
            raise SnapshotError("snapshot_reuse_source_invalid")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    _verify_file_set(root, pin)
    opener = urllib.request.build_opener(_HTTPSRedirect())
    deadline = time.monotonic() + 3600
    reused = 0
    for item in pin["files"]:
        destination = root / item["path"]
        if destination.exists() or _is_link(destination):
            _verify_file(root, item)
            reused += 1
            continue
        cached = reuse_from / item["path"] if reuse_from is not None else None
        use_cached = cached is not None and (cached.exists() or _is_link(cached))
        if use_cached and (_is_link(cached) or not cached.is_file()):
            raise SnapshotError("snapshot_file_missing_or_unsafe")
        partial = destination.with_suffix(destination.suffix + ".part")
        url = f"https://huggingface.co/{pin['model_id']}/resolve/{pin['revision']}/{item['path']}"
        created = False
        try:
            # Exclusive creation prevents following a stale/hostile partial-file symlink.
            with partial.open("xb") as output:
                created = True
                with (cached.open("rb") if use_cached else opener.open(url, timeout=60)) as stream:
                    if not use_cached and stream.status != 200:
                        raise SnapshotError("snapshot_download_failed")
                    size = 0
                    digest = hashlib.sha256()
                    while chunk := stream.read(1024 * 1024):
                        size += len(chunk)
                        if size > item["size"] or time.monotonic() > deadline:
                            raise SnapshotError("snapshot_download_limit")
                        digest.update(chunk)
                        output.write(chunk)
            if size != item["size"] or digest.hexdigest() != item["sha256"]:
                raise SnapshotError("snapshot_checksum_mismatch")
            # Both paths are on the same filesystem. Unlike rename on POSIX,
            # hard-link publication cannot replace a concurrently created file.
            os.link(partial, destination)
            reused += int(use_cached)
        except SnapshotError:
            raise
        except (OSError, urllib.error.URLError):
            raise SnapshotError("snapshot_download_failed") from None
        finally:
            if created:
                partial.unlink(missing_ok=True)
    return root, reused


def download_snapshot(path: Path) -> dict:
    """Download only pinned embedding files and verify embedding model identity."""
    root, _ = prepare_pinned_files(path, model_pin())
    return verify_snapshot(root)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Local directory ending in the pinned revision")
    parser.add_argument("--download", action="store_true", help="Explicitly download ~4.27 GB of public model artifacts")
    args = parser.parse_args()
    try:
        result = download_snapshot(args.path) if args.download else verify_snapshot(args.path)
    except (SnapshotError, OSError, json.JSONDecodeError) as exc:
        code = str(exc) if isinstance(exc, SnapshotError) else "snapshot_verification_failed"
        print(json.dumps({"verified": False, "code": code}))
        raise SystemExit(1) from None
    print(json.dumps(result))


if __name__ == "__main__":
    main()
