"""Offline security-gate parsing and fail-closed regression tests."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("audit", Path(__file__).resolve().parents[1] / "audit-python-locks.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class LockAuditTests(unittest.TestCase):
    def parse(self, name, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / name
            path.write_text(text, encoding="utf-8")
            return audit.locked_packages(path)

    def test_cpu_includes_registry_and_excludes_only_local_project(self):
        self.assertEqual(self.parse("uv.lock", '[[package]]\nname="pillow"\nversion="13.0.0"\nsource={registry="https://pypi.org/simple"}\n[[package]]\nname="app"\nversion="1"\nsource={editable="."}'), [("pillow", "13.0.0")])

    def test_unknown_source_fails_closed(self):
        with self.assertRaises(ValueError):
            self.parse("uv.lock", '[[package]]\nname="app"\nversion="1"\nsource={git="https://example.invalid/code"}')

    def test_build_backend_pin_is_audited_separately_from_runtime(self):
        self.assertEqual(self.parse("pyproject.toml", '[build-system]\nrequires=["hatchling==1.29.0"]'), [("hatchling", "1.29.0")])

    def test_unpinned_build_backend_fails_closed(self):
        with self.assertRaises(ValueError):
            self.parse("pyproject.toml", '[build-system]\nrequires=["hatchling>=1.29"]')

    def test_hash_lock_parses_continuation(self):
        text = '# profile\npillow==13.0.0 \\\n    --hash=sha256:' + 'a' * 64 + '\n'
        self.assertEqual(self.parse("gpu.lock", text), [("pillow", "13.0.0")])

    def test_unpinned_unhashed_and_empty_lock_fail(self):
        for text in ("pillow>=13", "pillow==13.0.0", "# empty"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.parse("gpu.lock", text)

    def test_advisories_are_not_dropped_or_counted_as_unique_cves(self):
        result = audit.summarize([("torch", "2.9.1")], {"results": [{"vulns": [{"id": "GHSA-test"}, {"id": "PYSEC-alias"}]}]})
        self.assertEqual(result[0]["advisory_ids"], ["GHSA-test", "PYSEC-alias"])

    def test_incomplete_malformed_response_fails_closed(self):
        for response in ({}, {"results": []}, {"results": [None]}, {"results": [{"vulns": None}]}, {"results": [{"vulns": [{}]}]}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                audit.summarize([("torch", "2.9.1")], response)


if __name__ == "__main__":
    unittest.main()
