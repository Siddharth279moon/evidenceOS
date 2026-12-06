"""Fail CI on critical image vulnerabilities or image secrets."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def check(path: Path) -> int:
    report = json.loads(path.read_text(encoding="utf-8"))
    if "Results" not in report:
        raise ValueError(f"scanner produced no Results field: {path.name}")
    counts: Counter[str] = Counter()
    for result in report["Results"]:
        for vulnerability in result.get("Vulnerabilities") or []:
            counts[str(vulnerability.get("Severity", "UNKNOWN"))] += 1
    secrets = sum(len(result.get("Secrets") or []) for result in report["Results"])
    vulnerabilities = ", ".join(f"{name}={counts[name]}" for name in sorted(counts)) or "none"
    print(f"{path.name}: vulnerabilities {vulnerabilities}; secrets={secrets}")
    return counts["CRITICAL"] + secrets


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("reports", nargs="+", type=Path)
    args = parser.parse_args()
    failures = sum(check(path) for path in args.reports)
    if failures:
        print(f"image security gate failed: {failures} critical vulnerabilities or secrets")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
