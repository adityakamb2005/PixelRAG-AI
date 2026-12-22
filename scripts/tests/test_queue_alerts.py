"""Verify the private monitor treats invalid or missing measurements as a failure."""
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("queue_alerts", Path(__file__).resolve().parents[1] / "queue-alerts.py")
queue_alerts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(queue_alerts)

FLAGS = ["--due-seconds", "300", "--expired-leases", "1", "--failed-jobs-24h", "3", "--deleting-seconds", "7200"]
HEADER = (",".join(queue_alerts.FIELDS) + "\r\n").encode("ascii")
EMPTY = HEADER + b"0,,0,0,0,0,0,0,0,\r\n"


class QueueAlertTests(unittest.TestCase):
    def run_probe(self, output: bytes = EMPTY, error: Exception | None = None) -> tuple[int, dict]:
        receipt = io.StringIO()
        with patch.object(queue_alerts.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, output),
                          side_effect=error), redirect_stdout(receipt):
            code = queue_alerts.main(FLAGS)
        self.assertNotIn("private-value", receipt.getvalue())
        return code, json.loads(receipt.getvalue())

    def test_empty_sample_and_threshold_boundary(self):
        code, receipt = self.run_probe()
        self.assertEqual((code, receipt["status"], receipt["breaches"]), (0, "ok", []))
        self.assertIsNone(receipt["metrics"]["oldest_due_seconds"])

        code, receipt = self.run_probe(HEADER + b"1,299,6,2,1,1,3,5,1,7200\n")
        self.assertEqual((code, receipt["status"]), (1, "alert"))
        self.assertEqual(receipt["breaches"], ["expired_leases", "failed_jobs_24h", "oldest_deleting_update_seconds"])
        code, receipt = self.run_probe(HEADER + b"1,300,0,0,0,0,0,0,0,\n")
        self.assertEqual((code, receipt["breaches"]), (1, ["oldest_due_seconds"]))

    def test_invalid_or_partial_output_never_emits_metrics(self):
        for output in (b"", EMPTY + b"0,,0,0,0,0,0,0,0,\r\n", HEADER + b"1,,0,0,0,0,0,0,0,\n",
                       HEADER + b"0,0,0,0,0,0,0,0,0,\n", HEADER + b"0,,0,0,0,-1,0,0,0,\n",
                       HEADER + b"0,,0,0,0,0,9223372036854775808,0,0,\n", HEADER + b'"private-value',
                       HEADER + b"\xff", b"*" * 2049):
            with self.subTest(output=output):
                self.assertEqual(self.run_probe(output), (2, {"status": "unavailable", "code": "invalid_queue_snapshot"}))

    def test_failed_queries_and_timeout_emit_only_safe_code(self):
        cases = [
            (subprocess.TimeoutExpired(["psql"], 12, output=b"private-value"), "queue_snapshot_timed_out"),
            (subprocess.CalledProcessError(3, ["psql"], stderr=b"private-value"), "queue_snapshot_failed"),
            (FileNotFoundError("private-value"), "queue_snapshot_failed"),
        ]
        for error, code in cases:
            with self.subTest(error=error):
                self.assertEqual(self.run_probe(error=error), (2, {"status": "unavailable", "code": code}))

    def test_probe_uses_fixed_noninteractive_sql_and_deadline(self):
        with patch.object(queue_alerts.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, EMPTY)) as run, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(queue_alerts.main(FLAGS), 0)
        args, options = run.call_args
        command = args[0]
        self.assertEqual(command[:3], ["psql", "-X", "-w"])
        self.assertEqual(command[-2:], ["--file", str(Path(queue_alerts.__file__).with_name("queue-health.sql"))])
        self.assertIn("--set=ON_ERROR_STOP=on", command)
        self.assertEqual(options["env"]["PGCONNECT_TIMEOUT"], "5")
        self.assertEqual(options["timeout"], 12)
        self.assertTrue(options["check"])
        self.assertEqual(options["stderr"], subprocess.DEVNULL)

    def test_all_thresholds_are_required_and_positive(self):
        for argv in (FLAGS[:-2], ["--due-seconds", "0", *FLAGS[2:]]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                queue_alerts.main(argv)
            self.assertEqual(error.exception.code, 2)
