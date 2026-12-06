from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

COMMANDS: dict[str, tuple[str, ...]] = {
    "install": ("uv", "sync", "--all-groups", "--frozen"),
    "format": ("uv", "run", "ruff", "format", "."),
    "lint": ("uv", "run", "ruff", "check", "."),
    "typecheck": ("uv", "run", "mypy"),
    "test": ("uv", "run", "pytest", "-m", "not integration"),
    "test-integration": ("uv", "run", "pytest", "-m", "integration"),
    "services-up": ("docker", "compose", "up", "--build", "--detach", "--wait"),
    "services-down": ("docker", "compose", "down"),
    "migrate": ("uv", "run", "alembic", "upgrade", "head"),
    "run-api": (
        "uv",
        "run",
        "uvicorn",
        "evidenceos.api.app:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
        "--reload",
    ),
    "run-worker": (
        "uv",
        "run",
        "celery",
        "-A",
        "evidenceos.worker:celery_app",
        "worker",
        "--loglevel=INFO",
    ),
}


def run(command: Sequence[str]) -> int:
    environment = os.environ.copy()
    environment.setdefault("UV_CACHE_DIR", str(Path.cwd() / ".uv-cache"))
    environment.setdefault("UV_PYTHON", sys.executable)
    return subprocess.run(command, check=False, env=environment).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Cross-platform EvidenceOS developer tasks")
    parser.add_argument("task", choices=sorted(COMMANDS))
    args = parser.parse_args()
    return run(COMMANDS[args.task])


if __name__ == "__main__":
    raise SystemExit(main())
