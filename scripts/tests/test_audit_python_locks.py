"""Offline security-gate parsing and fail-closed regression tests."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
import io
import json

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
        for response in ({}, {"results": []}, {"results": [None]}, {"results": [{"next_page_token": "more"}]},
                         {"results": [{"vulns": None}]}, {"results": [{"vulns": [{}]}]}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                audit.summarize([("torch", "2.9.1")], response)

    def test_candidate_queries_public_and_local_versions_and_fails_for_either(self):
        profiles = {"--candidate-cu130": "312", "--candidate-colab-cu130": "313"}
        for flag, python in profiles.items():
            for affected in ("2.13.0", "2.13.0+cu130"):
                def response(pairs):
                    self.assertIn(("torch", "2.13.0"), pairs)
                    self.assertIn(("torch", "2.13.0+cu130"), pairs)
                    return {"results": [{"vulns": [{"id": "synthetic-advisory"}]}
                                        if pair == ("torch", affected) else {} for pair in pairs]}

                out = io.StringIO()
                with self.subTest(flag=flag, affected=affected), patch("sys.argv", ["audit", flag]), \
                     patch.object(audit, "request_batch", side_effect=response), redirect_stdout(out):
                    self.assertEqual(audit.main(), 1)
                self.assertEqual(list(json.loads(out.getvalue())["scope"]), [f"services/ai/candidates/cu130-py{python}.lock"])

    def test_requalification_checks_every_target_and_keeps_pillow_failure_visible(self):
        out = io.StringIO()

        def response(pairs):
            self.assertIn(("torch", "2.13.0+cu129"), pairs)
            self.assertIn(("torch", "2.13.0+cu130"), pairs)
            self.assertIn(("transformers", "5.25.0"), pairs)
            return {"results": [{"vulns": [{"id": "synthetic-advisory"}]}
                                if name == "pillow" else {} for name, _ in pairs]}

        with patch("sys.argv", ["audit", "--requalification"]), \
             patch.object(audit, "request_batch", side_effect=response), redirect_stdout(out):
            self.assertEqual(audit.main(), 1)
        receipt = json.loads(out.getvalue())
        self.assertEqual(set(receipt["scope"]), {
            f"services/ai/candidates/{profile}-requalification.lock"
            for profile in ("cu129-py312", "cu130-py312", "cu130-py313")
        })
        self.assertEqual([finding["name"] for finding in receipt["findings"]], ["pillow"])

    def test_incumbent_audits_container_runtime_and_build_lock_separately(self):
        out = io.StringIO()

        def response(pairs):
            self.assertIn(("torch", "2.9.1+cu129"), pairs)
            self.assertIn(("torch", "2.9.1"), pairs)
            return {"results": [{} for _ in pairs]}

        with patch("sys.argv", ["audit", "--incumbent-gpu"]), \
             patch.object(audit, "request_batch", side_effect=response), redirect_stdout(out):
            self.assertEqual(audit.main(), 0)
        self.assertEqual(set(json.loads(out.getvalue())["scope"]), {
            "services/ai/requirements-gpu.lock", "services/ai/requirements-build.lock",
        })


if __name__ == "__main__":
    unittest.main()
