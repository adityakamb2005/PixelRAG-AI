"""Query public OSV records for exact locked versions; no environment/credentials read.

Default: API/AI CPU locks and pinned build tools. --include-gpu adds the reviewed
production CUDA and current Colab profiles. --incumbent-gpu selects just the incumbent
GPU runtime and its build dependencies. The candidate flags select the separate
CPython 3.12 or 3.13 candidate, and --requalification checks the proposed patch sets.
A finding or an unavailable audit fails closed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import tomllib
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
MAX_RESPONSE = 4 * 1024 * 1024


def locked_packages(path: Path) -> list[tuple[str, str]]:
    if path.name == "pyproject.toml":
        requires = tomllib.loads(path.read_text(encoding="utf-8"))["build-system"]["requires"]
        result = []
        for requirement in requires:
            match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s;]+)", requirement)
            if not match:
                raise ValueError("Unpinned build backend requirement")
            result.append(match.groups())
        if not result:
            raise ValueError("Empty build backend requirements")
        return result
    if path.name == "uv.lock":
        packages = tomllib.loads(path.read_text(encoding="utf-8"))["package"]
        result = []
        for package in packages:
            source = package["source"]
            if "registry" in source:
                result.append((package["name"], package["version"]))
            elif set(source) != {"editable"}:
                raise ValueError("Unreviewed non-registry dependency in CPU lock")
        return result
    lines = [line for line in path.read_text(encoding="utf-8").splitlines()
             if not line.lstrip().startswith("#")]
    result = []
    for line in "\n".join(lines).replace("\\\n", " ").splitlines():
        if not line.strip():
            continue
        parts = line.split()
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s;]+)", parts[0])
        if not match or len(parts) < 2 or not all(
            re.fullmatch(r"--hash=sha256:[a-f0-9]{64}", item) for item in parts[1:]
        ):
            raise ValueError("Unpinned or unhashed requirements lock entry")
        result.append(match.groups())
    if not result:
        raise ValueError("Empty dependency lock")
    return result


def request_batch(packages: list[tuple[str, str]]) -> dict:
    body = json.dumps({"queries": [
        {"package": {"ecosystem": "PyPI", "name": name}, "version": version}
        for name, version in packages
    ]}).encode()
    request = Request("https://api.osv.dev/v1/querybatch", data=body,
                      headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=45) as response:
        data = response.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise ValueError("OSV response exceeds limit")
    return json.loads(data)


def summarize(packages: list[tuple[str, str]], response: dict) -> list[dict]:
    results = response.get("results")
    if not isinstance(results, list) or len(results) != len(packages):
        raise ValueError("Incomplete OSV response")
    findings = []
    for (name, version), result in zip(packages, results, strict=True):
        if not isinstance(result, dict) or result.get("next_page_token"):
            raise ValueError("Invalid or incomplete OSV result")
        vulns = result.get("vulns", [])
        if not isinstance(vulns, list) or any(
            not isinstance(v, dict) or not isinstance(v.get("id"), str) or not v["id"]
            for v in vulns
        ):
            raise ValueError("Invalid OSV advisory IDs")
        if vulns:
            findings.append({"name": name, "version": version,
                             "advisory_ids": sorted({v["id"] for v in vulns})})
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--include-gpu", action="store_true")
    scope.add_argument("--incumbent-gpu", action="store_true",
                       help="Audit the default Linux GPU runtime and build dependency locks.")
    scope.add_argument("--candidate-cu130", action="store_true",
                       help="Audit only the isolated CPython 3.12 cu130 candidate.")
    scope.add_argument("--candidate-colab-cu130", action="store_true",
                       help="Audit only the isolated CPython 3.13 cu130 candidate.")
    scope.add_argument("--requalification", action="store_true",
                       help="Audit all three separate GPU requalification locks.")
    args = parser.parse_args()
    paths = ["services/api/uv.lock", "services/api/pyproject.toml", "services/ai/uv.lock",
             "services/ai/requirements-build.lock"]
    if args.include_gpu:
        paths += ["services/ai/requirements-gpu.lock", "notebooks/deps/colab-t4-py313.lock"]
    if args.incumbent_gpu:
        paths = ["services/ai/requirements-gpu.lock", "services/ai/requirements-build.lock"]
    if args.candidate_cu130:
        paths = ["services/ai/candidates/cu130-py312.lock"]
    if args.candidate_colab_cu130:
        paths = ["services/ai/candidates/cu130-py313.lock"]
    if args.requalification:
        paths = [f"services/ai/candidates/{profile}-requalification.lock"
                 for profile in ("cu129-py312", "cu130-py312", "cu130-py313")]
    try:
        scopes = {path: locked_packages(ROOT / path) for path in paths}
        exact = {pair for values in scopes.values() for pair in values}
        # PyPI advisories can name the public version without the CUDA local tag.
        packages = sorted(exact | {(name, version.split("+", 1)[0])
                                   for name, version in exact if "+" in version})
        findings = summarize(packages, request_batch(packages))
        print(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat(),
                          "source": "https://api.osv.dev/v1/querybatch",
                          "scope": {path: len(values) for path, values in scopes.items()},
                          "distinct_package_versions": len(packages),
                          "findings": findings, "audit_complete": True,
                          "gpu_execution_verified": False}, indent=2))
        return 1 if findings else 0
    except Exception as error:
        # Only the error class is logged; proxies/network exceptions may contain URLs.
        print(json.dumps({"audit_complete": False, "code": type(error).__name__}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
