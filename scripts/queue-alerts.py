"""Emit a private queue-monitor receipt using the existing read-only SQL probe."""
import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Sequence


SQL = Path(__file__).with_name("queue-health.sql").resolve()
FIELDS = (
    "due_jobs", "oldest_due_seconds", "delayed_jobs", "queued_retries",
    "leased_jobs", "expired_leases", "failed_jobs_24h", "frozen_ingest_jobs",
    "deleting_documents", "oldest_deleting_update_seconds",
)
AGE_COUNTS = {"oldest_due_seconds": "due_jobs", "oldest_deleting_update_seconds": "deleting_documents"}
THRESHOLDS = {
    "oldest_due_seconds": "due-seconds",
    "expired_leases": "expired-leases",
    "failed_jobs_24h": "failed-jobs-24h",
    "oldest_deleting_update_seconds": "deleting-seconds",
}


def bigint(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,19}", value) or (number := int(value)) > 2**63 - 1:
        raise ValueError("expected nonnegative bigint")
    return number


def positive(value: str) -> int:
    try:
        if (number := bigint(value)) > 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected a positive integer")


def parse_snapshot(raw: bytes) -> dict[str, int | None]:
    # The fixed SQL emits one row of bigint values or empty age fields.
    if len(raw) > 2048:
        raise ValueError("queue snapshot too large")
    rows = list(csv.reader(io.StringIO(raw.decode("ascii"), newline=""), strict=True))
    if len(rows) != 2 or tuple(rows[0]) != FIELDS or len(rows[1]) != len(FIELDS):
        raise ValueError("invalid queue snapshot shape")
    metrics = {field: None if field in AGE_COUNTS and value == "" else bigint(value)
               for field, value in zip(FIELDS, rows[1], strict=True)}
    for age, count in AGE_COUNTS.items():
        if (metrics[age] is None) != (metrics[count] == 0):
            raise ValueError("invalid queue snapshot age")
    return metrics


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for metric, option in THRESHOLDS.items():
        parser.add_argument(f"--{option}", dest=metric, type=positive, required=True)
    thresholds = vars(parser.parse_args(argv))

    try:
        result = subprocess.run(
            ["psql", "-X", "-w", "-q", "--csv", "--pset=null=", "--set=ON_ERROR_STOP=on", "--file", str(SQL)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, "PGCONNECT_TIMEOUT": "5"}, timeout=12, check=True,
        )
        metrics = parse_snapshot(result.stdout)
    except subprocess.TimeoutExpired:
        print(json.dumps({"status": "unavailable", "code": "queue_snapshot_timed_out"}))
        return 2
    except (OSError, subprocess.CalledProcessError):
        print(json.dumps({"status": "unavailable", "code": "queue_snapshot_failed"}))
        return 2
    except (ValueError, csv.Error):
        print(json.dumps({"status": "unavailable", "code": "invalid_queue_snapshot"}))
        return 2

    breaches = [metric for metric, threshold in thresholds.items() if (metrics[metric] or 0) >= threshold]
    print(json.dumps({"status": "alert" if breaches else "ok", "metrics": metrics, "breaches": breaches}))
    return 1 if breaches else 0


if __name__ == "__main__":
    raise SystemExit(main())
