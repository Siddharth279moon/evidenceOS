"""Validate zero-cost CI and the inactive AWS deployment design."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path) -> dict[str, Any]:
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    if not isinstance(data, dict):
        raise ValueError(f"invalid workflow document: {path.name}")
    return cast(dict[str, Any], data)


def validate() -> None:
    ci = load(ROOT / ".github/workflows/ci.yml")
    staging_path = ROOT / "infra/aws/staging.workflow.design.yml"
    staging = load(staging_path)
    ci_jobs = ci.get("jobs", {})
    if set(ci_jobs) != {"quality", "frontend", "infrastructure"}:
        raise ValueError("active CI must contain only zero-cost quality jobs")
    quality = str(ci_jobs["quality"])
    frontend = str(ci_jobs["frontend"])
    for required in (
        "ruff format --check",
        "tasks.py lint",
        "tasks.py typecheck",
        "tasks.py test",
        "tasks.py test-integration",
        "p10_evaluate.py --split ci --gate",
        "scan_secrets.py",
        "p15_publication_audit.py",
        "p15_check_docs.py",
    ):
        if required not in quality:
            raise ValueError(f"CI quality job is missing {required}")
    for required in (
        "npm ci",
        "npm audit",
        "npm run typecheck",
        "npm run lint",
        "npm run test",
        "npm run build",
    ):
        if required not in frontend:
            raise ValueError(f"CI frontend job is missing {required}")
    active = list((ROOT / ".github/workflows").glob("*.yml"))
    if any("configure-aws-credentials" in path.read_text(encoding="utf-8") for path in active):
        raise ValueError("an active workflow can assume an AWS role")
    triggers = staging.get("on", {}).get("workflow_run", {})
    if triggers.get("workflows") != ["CI"] or triggers.get("types") != ["completed"]:
        raise ValueError("staging must be triggered only by completed CI")
    deploy = staging["jobs"]["deploy"]
    condition = deploy.get("if", "")
    if "conclusion == 'success'" not in condition or "head_branch == 'main'" not in condition:
        raise ValueError("staging must require successful main CI")
    if deploy.get("environment") != "staging":
        raise ValueError("staging environment protection is required")
    if deploy.get("permissions", {}).get("id-token") != "write":
        raise ValueError("OIDC token permission is missing")
    serialized = str(staging)
    if "configure-aws-credentials@" not in serialized or "p14_deploy.py" not in serialized:
        raise ValueError("OIDC or deployment gate missing")
    if "AWS_ACCESS_KEY_ID" in serialized or "AWS_SECRET_ACCESS_KEY" in serialized:
        raise ValueError("permanent AWS key reference is forbidden")


if __name__ == "__main__":
    validate()
    print("zero-cost CI and inactive AWS design passed local validation")
