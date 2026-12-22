"""Check project and PixelRAG generated Storage capacity against private release ceilings."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Sequence


SQL = Path(__file__).with_name("storage-capacity.sql").resolve()
BIGINT_MAX = 2**63 - 1
FIELDS = {"project_objects", "invalid_size_objects", "project_bytes", "generated_bytes"}


def byte_limit(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) and int(value) <= BIGINT_MAX:
        return int(value)
    raise argparse.ArgumentTypeError("expected a positive byte ceiling")


def parse_capacity(raw: bytes) -> dict[str, int]:
    if len(raw) > 1024:
        raise ValueError("Storage capacity response too large")
    values = json.loads(raw.decode("ascii"))
    if (not isinstance(values, dict) or values.keys() != FIELDS
            or any(type(value) is not int or value < 0 for value in values.values())):
        raise ValueError("invalid Storage capacity response")
    if (values["invalid_size_objects"] > values["project_objects"]
            or values["generated_bytes"] > values["project_bytes"]
            or values["project_objects"] > BIGINT_MAX
            or values["project_bytes"] > BIGINT_MAX * values["project_objects"]):
        raise ValueError("inconsistent Storage capacity response")
    return values


def unavailable(code: str) -> int:
    print(json.dumps({"status": "unavailable", "code": code}))
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-project-bytes", type=byte_limit, required=True)
    parser.add_argument("--max-generated-bytes", type=byte_limit, required=True)
    args = parser.parse_args(argv)

    try:
        result = subprocess.run(
            ["psql", "-X", "-w", "-q", "-A", "-t", "--set=ON_ERROR_STOP=on", "--file", str(SQL)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={**os.environ, "PGCONNECT_TIMEOUT": "5"}, timeout=12, check=True,
        )
        metrics = parse_capacity(result.stdout)
    except subprocess.TimeoutExpired:
        return unavailable("storage_capacity_timed_out")
    except (OSError, subprocess.CalledProcessError):
        return unavailable("storage_capacity_query_failed")
    except (ValueError, RecursionError):
        return unavailable("invalid_storage_capacity_response")
    if metrics["invalid_size_objects"]:
        return unavailable("storage_size_metadata_incomplete")

    ceilings = {"project_bytes": args.max_project_bytes, "generated_bytes": args.max_generated_bytes}
    breaches = [field for field, ceiling in ceilings.items() if metrics[field] >= ceiling]
    print(json.dumps({"status": "alert" if breaches else "ok", "metrics": metrics, "breaches": breaches}))
    return 1 if breaches else 0


if __name__ == "__main__":
    raise SystemExit(main())
