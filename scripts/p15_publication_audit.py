"""List the exact public release files and reject common publication hazards."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import TypedDict

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_ROOT_FILES = {
    ".dockerignore",
    ".env.example",
    ".gitattributes",
    ".gitignore",
    "Dockerfile",
    "README.md",
    "alembic.ini",
    "docker-compose.demo.yml",
    "docker-compose.yml",
    "evidenceos_codex_execution_plan.md",
    "evidenceos_project_blueprint.md",
    "pyproject.toml",
    "uv.lock",
}
PUBLIC_DIRECTORIES = {
    ".github",
    "data",
    "docs",
    "evaluation",
    "frontend",
    "infra",
    "migrations",
    "scripts",
    "src",
    "tests",
}
EXCLUDED_DIRECTORIES = {
    ".git",
    ".local-demo",
    ".model-cache",
    ".mypy_cache",
    ".npm-cache",
    ".pytest_cache",
    ".ruff_cache",
    ".trivy-cache",
    ".uv-cache",
    ".venv",
    "__pycache__",
    "build",
    "coverage",
    "dist",
    "htmlcov",
    "models",
    "node_modules",
    "playwright-report",
    "test-results",
}
EXCLUDED_PREFIXES = (
    "evaluation/p14/scan/",
    "evaluation/p14/endpoint-local/",
)
PRIVATE_SUFFIXES = {
    ".db",
    ".key",
    ".onnx",
    ".p12",
    ".pem",
    ".pfx",
    ".pt",
    ".pth",
    ".safetensors",
    ".sqlite",
    ".sqlite3",
}
SECRET_PATTERNS = {
    "AWS key": re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "GitHub token": re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "OpenAI-style key": re.compile(rb"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "private-key block": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "local user home": re.compile(rb"(?i)(?:[A-Z]:[\\/]|/mnt/[a-z]/)Users[\\/]"),
}
EMAIL = re.compile(r"(?<![A-Za-z0-9_.+-])([A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
MAX_FILE_SIZE = 20 * 1024 * 1024
TEXT_SUFFIXES = {
    ".css",
    ".csv",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".md",
    ".mjs",
    ".py",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".yaml",
    ".yml",
}
SYNTHETIC_EMAIL_DOMAINS = ("example.com", "example.test", "example.invalid")


class FileRecord(TypedDict):
    path: str
    bytes: int
    sha256: str


def candidate_paths() -> list[Path]:
    paths = [ROOT / name for name in sorted(PUBLIC_ROOT_FILES)]
    for directory in sorted(PUBLIC_DIRECTORIES):
        base = ROOT / directory
        for current, subdirs, filenames in os.walk(base, followlinks=False):
            subdirs[:] = [
                name
                for name in subdirs
                if name not in EXCLUDED_DIRECTORIES
                and not name.startswith(".pytest-")
                and name != ".vite"
            ]
            for filename in filenames:
                path = Path(current) / filename
                relative = path.relative_to(ROOT).as_posix()
                if any(relative.startswith(prefix) for prefix in EXCLUDED_PREFIXES):
                    continue
                if filename.startswith(".env") or filename in {"credentials.json", "secrets.json"}:
                    continue
                if path.suffix.lower() in PRIVATE_SUFFIXES or path.suffix.lower() in {
                    ".pyc",
                    ".pyo",
                }:
                    continue
                paths.append(path)
    return sorted(paths)


def audit(paths: list[Path]) -> tuple[list[FileRecord], list[str]]:
    records: list[FileRecord] = []
    findings: list[str] = []
    for path in paths:
        relative = path.relative_to(ROOT).as_posix()
        if not path.is_file() or path.is_symlink():
            findings.append(f"missing or linked public file: {relative}")
            continue
        data = path.read_bytes()
        if len(data) > MAX_FILE_SIZE:
            findings.append(f"oversized public file: {relative} ({len(data)} bytes)")
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(data):
                findings.append(f"{relative}: possible {label}")
        if path.suffix.lower() in TEXT_SUFFIXES:
            for address in EMAIL.findall(data.decode("utf-8", errors="replace")):
                domain = address.rsplit("@", 1)[1].lower()
                if domain not in SYNTHETIC_EMAIL_DOMAINS:
                    findings.append(f"{relative}: non-synthetic email address")
                    break
        records.append(
            {
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    return records, findings


def main() -> int:
    paths = candidate_paths()
    records, findings = audit(paths)
    totals = Counter(record["path"].split("/", 1)[0] for record in records)
    payload = {
        "scope": "candidate public files only; generated local files excluded",
        "file_count": len(records),
        "total_bytes": sum(record["bytes"] for record in records),
        "top_level_counts": dict(sorted(totals.items())),
        "files": records,
        "findings": findings,
    }
    output = ROOT / ".local-demo/p15-publication-manifest.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    paths_file = ROOT / ".local-demo/p15-public-paths.txt"
    paths_file.write_text(
        "\n".join(str(record["path"]) for record in records) + "\n", encoding="utf-8"
    )
    print(f"Candidate public files: {len(records)}; bytes: {payload['total_bytes']}")
    print(f"Audit manifest: {output}")
    print(f"Exact public paths: {paths_file}")
    if findings:
        print("Publication audit findings:")
        for finding in findings:
            print(f"- {finding}")
        return 1
    print("No candidate-file secret, private-email, linked-file, or size finding")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
