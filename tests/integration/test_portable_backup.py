"""Synthetic signed/encrypted archive and isolated PostgreSQL restore rehearsal."""

import importlib.util
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4
import zipfile

import asyncpg
import pytest

from test_postgres_races import HERE, ROOT, cluster, initialized, new_owner, pool


spec = importlib.util.spec_from_file_location("portable_backup", ROOT / "scripts/portable-backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


@pytest.fixture
def signing(tmp_path):
    gpg = os.environ.get("PIXELRAG_TEST_GPG") or shutil.which("gpg")
    if not gpg:
        pytest.skip("GnuPG is required for the encrypted backup rehearsal")
    home = tmp_path / "gpg"
    home.mkdir(mode=0o700)

    def key_command(*args):
        return subprocess.run(
            backup.gpg_command(gpg, home, "--pinentry-mode", "loopback", "--passphrase", "", *args),
            check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        ).stdout

    try:
        key_command("--quick-gen-key", "Local fixture", "ed25519", "sign", "0")
        rows = key_command("--with-colons", "--list-secret-keys").decode().splitlines()
        signer = next(line.split(":")[9] for line in rows if line.startswith("fpr:"))
        key_command("--quick-add-key", signer, "cv25519", "encr", "0")
        yield gpg, home, signer
    finally:
        gpgconf = Path(gpg).with_name("gpgconf" + Path(gpg).suffix)
        if gpgconf.is_file():
            subprocess.run([str(gpgconf), "--homedir", backup.gpg_path(gpg, home), "--kill", "gpg-agent"],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)


def test_restore_rejects_unknown_members_before_publication(tmp_path):
    path = tmp_path / "suspect.zip"
    database = b"fixture"
    manifest = {"format": 1, "ready_documents": 0, "files": {
        "database.sql": {"size": len(database), "sha256": hashlib.sha256(database).hexdigest()},
        "../outside": {"size": 7, "sha256": "a" * 64},
    }}
    with zipfile.ZipFile(path, "w") as stream:
        stream.writestr("manifest.json", json.dumps(manifest))
        stream.writestr("database.sql", database)
        stream.writestr("../outside", "outside")
    with pytest.raises(backup.InvalidBundle):
        backup.extract(path, tmp_path / "staging")
    assert not (tmp_path / "outside").exists()


def test_manifest_rejects_duplicate_object_fields():
    raw = b'{"format":1,"format":1,"ready_documents":0,"files":{}}'
    with pytest.raises(backup.InvalidBundle):
        backup.parse_manifest(raw)


@pytest.mark.parametrize("fault", ["missing", "unexpected", "wrong_bytes", "wrong_size", "manifest_changed", "junction"])
def test_readback_rejects_missing_changed_and_unexpected_object_bytes(tmp_path, monkeypatch, fault):
    objects = tmp_path / "objects"
    for bucket in backup.BUCKETS:
        (objects / bucket).mkdir(parents=True)
    expected = objects / "documents" / str(uuid4()) / str(uuid4()) / "original.pdf"
    expected.parent.mkdir(parents=True)
    payload = b"fixture"
    expected.write_bytes(payload)
    entries = {"objects/" + expected.relative_to(objects).as_posix():
               {"size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}}
    entries["database.sql"] = {"size": 1, "sha256": "a" * 64}
    manifest = tmp_path / "manifest.json"
    raw = json.dumps({"format": 1, "ready_documents": 1, "files": entries}).encode()
    manifest.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    assert backup.verify_readback(manifest, digest, objects)["bytes_verified"] == len(payload)
    if fault == "missing":
        expected.unlink()
    elif fault == "unexpected":
        (objects / "page-images" / "unowned.png").write_bytes(payload)
    elif fault == "wrong_bytes":
        expected.write_bytes(payload[::-1])
    elif fault == "wrong_size":
        expected.write_bytes(payload + b"!")
    elif fault == "manifest_changed":
        manifest.write_bytes(raw + b" ")
    else:
        monkeypatch.setattr(Path, "is_junction", lambda path: path.name == expected.parent.name)
    with pytest.raises(backup.InvalidBundle):
        backup.verify_readback(manifest, digest, objects)


async def test_encrypt_restore_database_and_check_private_objects(tmp_path, signing, pool, initialized):
    gpg, home, signer = signing
    owner, document, page, version = await new_owner(pool), uuid4(), uuid4(), uuid4()
    source = tmp_path / "source"
    originals = f"{owner}/{document}"
    objects = {
        f"documents/{originals}/original.pdf": b"synthetic source fixture",
        f"page-images/{originals}/{page}.png": b"synthetic page fixture",
        f"retrieval-artifacts/{originals}/{version}/index.faiss": b"index fixture",
        f"retrieval-artifacts/{originals}/{version}/manifest.json": b"manifest fixture",
    }
    for asset, payload in objects.items():
        path = source / "objects" / asset
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    # The fixture dump is a known synthetic SQL export. It contains no live credentials or document data.
    sql = f"""
      INSERT INTO auth.users VALUES ('{owner}');
      INSERT INTO public.documents(id,owner_id,title,filename,byte_size,sha256,storage_path,
          status,page_count,index_version,pipeline_fingerprint)
        VALUES ('{document}','{owner}','fixture','fixture.pdf',1,repeat('a',64),'{originals}/original.pdf',
                'ready',1,'{version}','fixture');
      INSERT INTO public.document_pages(id,owner_id,document_id,page_number,image_path,width,height,image_sha256)
        VALUES ('{page}','{owner}','{document}',1,'{originals}/{page}.png',1,1,repeat('b',64));
    """
    (source / "database.sql").write_text(sql, encoding="utf-8")
    encrypted, restored = tmp_path / "bundle.gpg", tmp_path / "restored"
    assert backup.pack(gpg, home, signer, signer, source, encrypted, 1) == {"ready_documents": 1, "files": 5}
    ciphertext = encrypted.read_bytes()
    assert not any(value in ciphertext for value in objects.values())
    with pytest.raises(backup.InvalidBundle):
        backup.unpack(gpg, home, "A" * 40, encrypted, restored)
    assert not restored.exists()
    damaged = tmp_path / "truncated.gpg"
    damaged.write_bytes(ciphertext[:-20])
    with pytest.raises(subprocess.CalledProcessError):
        backup.unpack(gpg, home, signer, damaged, restored)
    assert not restored.exists()
    report = backup.unpack(gpg, home, signer, encrypted, restored)
    manifest = restored / "manifest.json"
    expected_manifest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert report == {"ready_documents": 1, "files": 5, "manifest_sha256": expected_manifest}
    assert (restored / "database.sql").read_text(encoding="utf-8") == sql
    assert {path: (restored / "objects" / path).read_bytes() for path in objects} == objects
    readback = tmp_path / "storage-readback"
    shutil.copytree(restored / "objects", readback)
    assert backup.verify_readback(manifest, report["manifest_sha256"], readback) == {
        "objects_verified": 4, "bytes_verified": sum(map(len, objects.values())), "manifest_sha256": expected_manifest,
    }
    with pytest.raises(backup.InvalidBundle):
        backup.unpack(gpg, home, signer, encrypted, restored)

    name = "restore_" + uuid4().hex
    await pool.execute(f"create database {name}")
    connection = await asyncpg.connect(**{**initialized, "database": name})
    try:
        stubs = (HERE / "supabase-stubs.sql").read_text().splitlines()[1:]
        await connection.execute("\n".join(stubs))
        for migration in sorted((ROOT / "infrastructure/migrations").glob("*.sql")):
            await connection.execute(migration.read_text(encoding="utf-8"))
        await connection.execute((restored / "database.sql").read_text(encoding="utf-8"))
        await connection.execute("alter table storage.objects add column name text")
        for path in objects:
            bucket, key = path.split("/", 1)
            await connection.execute("insert into storage.objects(bucket_id,name) values($1,$2)", bucket, key)
        await connection.execute("set pixelrag.expected_ready_documents='1'")
        await connection.execute((ROOT / "scripts/verify-restored-sources.sql").read_text(encoding="utf-8"))
    finally:
        await connection.close()
