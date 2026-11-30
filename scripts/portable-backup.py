"""Sign and encrypt a local PixelRAG database and Storage export with GnuPG."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile


BUCKETS = ("documents", "page-images", "retrieval-artifacts")
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
OBJECT = {
    "documents": "original[.]pdf",
    "page-images": UUID + "[.]png",
    "retrieval-artifacts": UUID + "/(?:index[.]faiss|manifest[.]json)",
}
MAX_FILES = 20_000
MAX_BYTES = 32 * 1024**3
MAX_MANIFEST = 8 * 1024**2
MAX_ARCHIVE = MAX_BYTES + MAX_MANIFEST + 32 * 1024**2
BLOCK = 1024**2


class InvalidBundle(Exception):
    """The requested archive or export violates the backup format."""


def allowed(name: str) -> bool:
    if name == "database.sql":
        return True
    parts = name.split("/", 2)
    return (len(parts) == 3 and parts[0] == "objects" and parts[1] in OBJECT
            and re.fullmatch(f"{UUID}/{UUID}/{OBJECT[parts[1]]}", parts[2]) is not None)


def is_indirection(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def filesystem_path(path: Path) -> Path:
    absolute = path.resolve()
    name = str(absolute)
    if os.name != "nt" or name.startswith("\\\\?\\"):
        return absolute
    if name.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + name[2:])
    return Path("\\\\?\\" + name)


def source_files(source: Path):
    if {item.name for item in source.iterdir()} != {"database.sql", "objects"}:
        raise InvalidBundle()
    dump, objects = source / "database.sql", source / "objects"
    if is_indirection(dump) or not dump.is_file() or dump.stat().st_size == 0:
        raise InvalidBundle()
    yield "database.sql", dump
    yield from object_files(objects)


def object_files(objects: Path):
    if is_indirection(objects) or not objects.is_dir() or {p.name for p in objects.iterdir()} != set(BUCKETS):
        raise InvalidBundle()
    for folder, directories, files in os.walk(objects, followlinks=False, onerror=_walk_error):
        base = Path(folder)
        for name in directories:
            path = base / name
            if is_indirection(path) or len(path.relative_to(objects).parts) > 4:
                raise InvalidBundle()
        for name in files:
            path = base / name
            relative = "objects/" + path.relative_to(objects).as_posix()
            if is_indirection(path) or not path.is_file() or not allowed(relative):
                raise InvalidBundle()
            yield relative, path


def _walk_error(error: OSError) -> None:
    raise error


def copy_and_hash(reader, writer, expected_size: int) -> str:
    digest = hashlib.sha256()
    remaining = expected_size
    while remaining:
        block = reader.read(min(BLOCK, remaining))
        if not block:
            raise InvalidBundle()
        remaining -= len(block)
        digest.update(block)
        if writer is not None:
            writer.write(block)
    if reader.read(1):
        raise InvalidBundle()
    return digest.hexdigest()


def archive(source: Path, destination: Path, ready_documents: int) -> dict:
    if type(ready_documents) is not int or not 0 <= ready_documents <= MAX_FILES:
        raise InvalidBundle()
    entries = {}
    total = 0
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_STORED) as bundle:
        for name, path in source_files(source):
            size = path.stat().st_size
            total += size
            if len(entries) >= MAX_FILES or total > MAX_BYTES or not size:
                raise InvalidBundle()
            with path.open("rb") as file, bundle.open(name, "w", force_zip64=True) as target:
                entries[name] = {"size": size, "sha256": copy_and_hash(file, target, size)}
        manifest = {"format": 1, "ready_documents": ready_documents, "files": entries}
        bundle.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
    return summary(manifest)


def summary(manifest: dict) -> dict:
    return {"ready_documents": manifest["ready_documents"], "files": len(manifest["files"])}


def parse_manifest(raw: bytes) -> dict:
    if not 0 < len(raw) <= MAX_MANIFEST:
        raise InvalidBundle()

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidBundle()
            result[key] = value
        return result

    manifest = json.loads(raw, object_pairs_hook=unique)
    if (not isinstance(manifest, dict) or set(manifest) != {"format", "ready_documents", "files"}
            or type(manifest["format"]) is not int or manifest["format"] != 1
            or type(manifest["ready_documents"]) is not int or not 0 <= manifest["ready_documents"] <= MAX_FILES
            or not isinstance(manifest["files"], dict) or not 1 <= len(manifest["files"]) <= MAX_FILES
            or "database.sql" not in manifest["files"]):
        raise InvalidBundle()
    total = 0
    for name, entry in manifest["files"].items():
        if (not allowed(name) or not isinstance(entry, dict) or set(entry) != {"size", "sha256"}
                or type(entry["size"]) is not int or not 0 < entry["size"] <= MAX_BYTES
                or not isinstance(entry["sha256"], str) or re.fullmatch("[a-f0-9]{64}", entry["sha256"]) is None):
            raise InvalidBundle()
        total += entry["size"]
        if total > MAX_BYTES:
            raise InvalidBundle()
    return manifest


def extract(archive_path: Path, destination: Path) -> dict:
    with zipfile.ZipFile(archive_path) as bundle:
        members = bundle.infolist()
        names = {item.filename for item in members}
        if not 2 <= len(members) <= MAX_FILES + 1 or len(names) != len(members):
            raise InvalidBundle()
        index = bundle.getinfo("manifest.json")
        if index.file_size > MAX_MANIFEST or any(m.compress_type != zipfile.ZIP_STORED for m in members):
            raise InvalidBundle()
        raw = bundle.read(index)
        manifest = parse_manifest(raw)
        entries = manifest["files"]
        if set(entries) != names - {"manifest.json"} or sum(m.file_size for m in members) > MAX_ARCHIVE:
            raise InvalidBundle()
        for bucket in BUCKETS:
            (destination / "objects" / bucket).mkdir(parents=True)
        for name, entry in entries.items():
            size = entry["size"]
            digest = entry["sha256"]
            if size != bundle.getinfo(name).file_size:
                raise InvalidBundle()
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(name) as reader, target.open("xb") as writer:
                if copy_and_hash(reader, writer, size) != digest:
                    raise InvalidBundle()
        (destination / "manifest.json").write_bytes(raw)
    return {**summary(manifest), "manifest_sha256": hashlib.sha256(raw).hexdigest()}


def verify_readback(manifest_path: Path, expected_sha: str, objects: Path) -> dict:
    """Compare an isolated Storage readback export with the verified backup manifest."""
    if (is_indirection(manifest_path) or not manifest_path.is_file()
            or is_indirection(objects) or not objects.is_dir()):
        raise InvalidBundle()
    with filesystem_path(manifest_path).open("rb") as stream:
        raw = stream.read(MAX_MANIFEST + 1)
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise InvalidBundle()
    manifest = parse_manifest(raw)
    expected = {name: entry for name, entry in manifest["files"].items() if name != "database.sql"}
    count, total = 0, 0
    for name, path in object_files(filesystem_path(objects)):
        entry = expected.pop(name, None)
        if entry is None or path.stat().st_size != entry["size"]:
            raise InvalidBundle()
        with path.open("rb") as stream:
            if copy_and_hash(stream, None, entry["size"]) != entry["sha256"]:
                raise InvalidBundle()
        count += 1
        total += entry["size"]
    if expected:
        raise InvalidBundle()
    return {"objects_verified": count, "bytes_verified": total, "manifest_sha256": expected_sha}


def gpg_path(executable: str, path: Path) -> str:
    resolved = str(path.resolve())
    if os.name == "nt":
        # A Git for Windows GnuPG agent requires an MSYS homedir and path style.
        binary = Path(shutil.which(executable) or executable)
        cygpath = binary.with_name("cygpath.exe")
        if cygpath.is_file():
            if resolved.startswith("\\\\?\\UNC\\"):
                resolved = "\\\\" + resolved[8:]
            else:
                resolved = resolved.removeprefix("\\\\?\\")
            result = subprocess.run([str(cygpath), "-u", resolved], check=True, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5)
            return result.stdout.removesuffix("\n")
    return resolved


def gpg_command(executable: str, home: Path, *args: str) -> list[str]:
    return [executable, "--homedir", gpg_path(executable, home.resolve(strict=True)), "--no-options", "--batch",
            "--no-tty", "--no-auto-key-retrieve", "--no-auto-key-import", *args]


def fingerprint(value: str) -> str:
    if not re.fullmatch("[0-9A-Fa-f]{40}", value):
        raise argparse.ArgumentTypeError("Use a full 40-character OpenPGP fingerprint.")
    return value.upper()


def pack(executable: str, home: Path, signer: str, recipient: str, source: Path,
         output: Path, ready_documents: int) -> dict:
    if is_indirection(source):
        raise InvalidBundle()
    source = source.resolve(strict=True)
    if output.exists() or output.is_symlink() or source in output.parent.resolve(strict=True).parents:
        raise InvalidBundle()
    if source == output.parent.resolve():
        raise InvalidBundle()
    with tempfile.TemporaryDirectory(prefix="pack-", dir=filesystem_path(output.parent)) as work:
        path = Path(work)
        report = archive(filesystem_path(source), path / "bundle.zip", ready_documents)
        encrypted = path / "bundle.gpg"
        subprocess.run(gpg_command(
            executable, home, "--compress-algo", "none", "--local-user", signer + "!",
            "--trust-model", "always",
            "--recipient", recipient, "--output", gpg_path(executable, encrypted), "--encrypt", "--sign",
            gpg_path(executable, path / "bundle.zip"),
        ), check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1800)
        # Hard-link only the completed ciphertext. The destination may never be overwritten.
        os.link(encrypted, output)
    return report


def unpack(executable: str, home: Path, signer: str, encrypted: Path, output: Path) -> dict:
    if (output.exists() or output.is_symlink() or is_indirection(encrypted)
            or not encrypted.is_file() or encrypted.stat().st_size > MAX_ARCHIVE):
        raise InvalidBundle()
    with tempfile.TemporaryDirectory(prefix="verify-", dir=filesystem_path(output.parent)) as work:
        path = Path(work)
        plain = path / "bundle.zip"
        result = subprocess.run(gpg_command(
            executable, home, "--max-output", str(MAX_ARCHIVE), "--status-fd", "1",
            "--output", gpg_path(executable, plain), "--decrypt", gpg_path(executable, encrypted),
        ), check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=1800)
        fields = [line.split() for line in result.stdout.splitlines() if line.startswith(b"[GNUPG:] ")]
        signatures = [entry[2] for entry in fields if len(entry) >= 3 and entry[1] == b"VALIDSIG"]
        if signatures != [signer.encode("ascii")] or [b"[GNUPG:]", b"DECRYPTION_OKAY"] not in fields:
            raise InvalidBundle()
        verified = path / "verified"
        verified.mkdir()
        report = extract(plain, verified)
        output = filesystem_path(output)
        output.mkdir(mode=0o700)
        for name in ("objects", "database.sql", "manifest.json"):
            (verified / name).rename(output / name)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpg", default="gpg")
    parser.add_argument("--keyring", type=Path)
    parser.add_argument("--signer", type=fingerprint)
    commands = parser.add_subparsers(dest="command", required=True)
    encrypt = commands.add_parser("pack")
    encrypt.add_argument("--recipient", required=True, type=fingerprint)
    encrypt.add_argument("--ready-documents", required=True, type=int)
    for command in (encrypt, commands.add_parser("unpack")):
        command.add_argument("input", type=Path)
        command.add_argument("output", type=Path)
    readback = commands.add_parser("verify-readback")
    readback.add_argument("--manifest-sha256", required=True)
    readback.add_argument("manifest", type=Path)
    readback.add_argument("objects", type=Path)
    args = parser.parse_args()
    if args.command != "verify-readback" and (args.keyring is None or args.signer is None):
        parser.error("--keyring and --signer are required for encrypted backup commands")
    try:
        inputs = args.gpg, args.keyring, args.signer
        if args.command == "pack":
            receipt = pack(*inputs, args.recipient, args.input, args.output, args.ready_documents)
        elif args.command == "unpack":
            receipt = unpack(*inputs, args.input, args.output)
        else:
            receipt = verify_readback(args.manifest, args.manifest_sha256, args.objects)
    except (InvalidBundle, KeyError, TypeError, ValueError, zipfile.BadZipFile, OSError, subprocess.SubprocessError):
        print('{"code":"backup_bundle_unconfirmed"}')
        return 1
    print(json.dumps(receipt))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
