from __future__ import annotations

import argparse
import re
from pathlib import Path

PATTERNS: dict[str, re.Pattern[bytes]] = {
    "AWS access key": re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "GitHub token": re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "OpenAI-style key": re.compile(rb"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "private key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
}
SKIPPED_PARTS = {
    ".git",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".pytest-p13",
    ".ruff_cache",
    ".uv-cache",
    ".npm-cache",
    ".local-demo",
    ".model-cache",
    ".trivy-cache",
    "__pycache__",
    "node_modules",
    "dist",
    "test-results",
}


def scan(root: Path) -> list[str]:
    findings: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or SKIPPED_PARTS.intersection(path.parts):
            continue
        if path.stat().st_size > 1_000_000:
            continue
        content = path.read_bytes()
        for label, pattern in PATTERNS.items():
            if pattern.search(content):
                findings.append(f"{path.relative_to(root)}: potential {label}")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scan repository files for high-confidence secrets"
    )
    parser.add_argument("root", nargs="?", default=".")
    args = parser.parse_args()
    findings = scan(Path(args.root).resolve())
    if findings:
        print("\n".join(findings))
        return 1
    print("Secret scan passed: no high-confidence patterns found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
