"""Check private Storage capacity receipts and fail-closed reporting."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "storage_capacity", Path(__file__).resolve().parents[1] / "storage-capacity.py",
)
storage_capacity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage_capacity)

FLAGS = ["--max-project-bytes", "500", "--max-generated-bytes", "200"]


def snapshot(*, total=499, generated=199, invalid=0, objects=4):
    return json.dumps({
        "project_objects": objects, "project_bytes": total,
        "generated_bytes": generated, "invalid_size_objects": invalid,
    }).encode("ascii")


class StorageCapacityTests(unittest.TestCase):
    def run_probe(self, output=None, error=None):
        if output is None:
            output = snapshot()
        receipt = io.StringIO()
        with patch.object(storage_capacity.subprocess, "run", side_effect=error,
                          return_value=subprocess.CompletedProcess([], 0, output)), redirect_stdout(receipt):
            code = storage_capacity.main(FLAGS)
        text = receipt.getvalue()
        self.assertNotIn("private-proof-marker", text)
        return code, json.loads(text)

    def test_both_thresholds_are_checked_inclusively(self):
        self.assertEqual(self.run_probe()[0], 0)
        self.assertEqual(self.run_probe(snapshot(total=0, generated=0, objects=0))[0], 0)
        self.assertEqual(self.run_probe(snapshot(total=499, generated=200))[1]["breaches"], ["generated_bytes"])
        self.assertEqual(self.run_probe(snapshot(total=500, generated=199))[1]["breaches"], ["project_bytes"])
        code, receipt = self.run_probe(snapshot(total=500, generated=200))
        self.assertEqual((code, receipt["status"]), (1, "alert"))
        self.assertEqual(receipt["breaches"], ["project_bytes", "generated_bytes"])

    def test_metadata_gap_and_malformed_snapshots_do_not_emit_partial_counts(self):
        self.assertEqual(self.run_probe(snapshot(invalid=1)), (2, {
            "status": "unavailable", "code": "storage_size_metadata_incomplete",
        }))
        for invalid in (b"", b"private-proof-marker", b"{}{}", b"x" * 1025, bytes([255]),
                        snapshot(objects=0), snapshot(invalid=5), snapshot(generated=600),
                        snapshot(generated=True), snapshot(total=-1)):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.run_probe(invalid), (2, {
                    "status": "unavailable", "code": "invalid_storage_capacity_response",
                }))

    def test_timeout_and_query_failure_are_redacted(self):
        for error, code in (
            (subprocess.TimeoutExpired(["psql"], 12, output=b"private-proof-marker"), "storage_capacity_timed_out"),
            (subprocess.CalledProcessError(3, ["psql"], stderr=b"private-proof-marker"), "storage_capacity_query_failed"),
            (OSError("private-proof-marker"), "storage_capacity_query_failed"),
        ):
            with self.subTest(code=code):
                self.assertEqual(self.run_probe(error=error), (2, {"status": "unavailable", "code": code}))

    def test_database_probe_uses_fixed_noninteractive_sql_and_deadline(self):
        with patch.object(storage_capacity.subprocess, "run",
                          return_value=subprocess.CompletedProcess([], 0, snapshot())) as run, redirect_stdout(io.StringIO()):
            self.assertEqual(storage_capacity.main(FLAGS), 0)
        command = run.call_args.args[0]
        options = run.call_args.kwargs
        self.assertEqual(command[:3], ["psql", "-X", "-w"])
        self.assertEqual(command[-2:], ["--file", str(Path(storage_capacity.__file__).with_name("storage-capacity.sql"))])
        self.assertIn("--set=ON_ERROR_STOP=on", command)
        self.assertEqual(options["env"]["PGCONNECT_TIMEOUT"], "5")
        self.assertEqual(options["timeout"], 12)
        self.assertTrue(options["check"])
        self.assertEqual(options["stderr"], subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
