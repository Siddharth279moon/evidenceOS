from __future__ import annotations

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from zipfile import is_zipfile

import httpx
import pytest
from pydantic import ValidationError

from evidenceos.config import Settings

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def test_staging_settings_use_runtime_secrets_and_tls() -> None:
    settings = Settings(
        _env_file=None,
        environment="staging",
        auth_signing_secret="s" * 40,
        db_host="private-db.internal",
        db_user="app",
        db_password="test:secret/@",
        redis_host="private-cache.internal",
        redis_auth_token="test:redis/@",
        object_storage_use_iam=True,
    )
    assert "test%3Asecret%2F%40" in settings.postgres_dsn.get_secret_value()
    assert "sslmode=require" in settings.postgres_dsn.get_secret_value()
    assert str(settings.redis_url).startswith("rediss://")
    assert settings.object_storage_endpoint_url is None
    assert settings.object_storage_access_key is None
    assert settings.object_storage_secret_key is None
    assert settings.object_storage_secure is True
    assert "test:secret" not in repr(settings)


def test_staging_rejects_local_object_credentials() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="staging", auth_signing_secret="s" * 40)


def test_cloudformation_template_is_deterministic_and_private(tmp_path: Path) -> None:
    target = tmp_path / "template.json"
    subprocess.run(
        [sys.executable, str(ROOT / "infra/aws/staging.py"), "--output", str(target)],
        check=True,
    )
    assert target.read_bytes() == (ROOT / "infra/aws/staging.generated.json").read_bytes()
    template = json.loads(target.read_text(encoding="utf-8"))
    assert target.stat().st_size < 51_200
    resources = template["Resources"]
    assert resources["Database"]["Properties"]["PubliclyAccessible"] is False
    assert resources["Database"]["Properties"]["StorageEncrypted"] is True
    assert resources["Cache"]["Properties"]["TransitEncryptionEnabled"] is True
    assert resources["Cache"]["Properties"]["AtRestEncryptionEnabled"] is True
    assert resources["Objects"]["Properties"]["PublicAccessBlockConfiguration"]["BlockPublicPolicy"]
    assert resources["AppRepository"]["Properties"]["ImageTagMutability"] == "IMMUTABLE"
    assert resources["DeployRole"]["Properties"]["AssumeRolePolicyDocument"]["Statement"][0][
        "Condition"
    ]["StringEquals"]["token.actions.githubusercontent.com:sub"] == {
        "Fn::Sub": "repo:${GitHubOwner}/${GitHubRepository}:environment:staging"
    }
    assert "MasterUserSecret.SecretArn" not in json.dumps(resources["ExecutionRole"])
    assert "MasterUserSecret.SecretArn" in json.dumps(resources["MigrationExecutionRole"])
    assert resources["Budget"]["Properties"]["Budget"]["BudgetLimit"]["Amount"] == 75


def test_workflow_structure_and_no_permanent_aws_keys() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/p14_validate_workflows.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_migration_dsn_percent_encodes_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVIDENCEOS_DB_HOST", "private-db.internal")
    monkeypatch.setenv("EVIDENCEOS_DB_NAME", "evidenceos")
    monkeypatch.setenv("EVIDENCEOS_ADMIN_USER", "admin")
    monkeypatch.setenv("EVIDENCEOS_ADMIN_PASSWORD", "synthetic:/@")
    from scripts.p14_migrate import _admin_dsn

    assert "synthetic%3A%2F%40" in _admin_dsn()


def test_scan_gate_fails_on_critical_and_rejects_missing_results(tmp_path: Path) -> None:
    from scripts.p14_scan_gate import check

    report = tmp_path / "scan.json"
    report.write_text(json.dumps({"Results": [{"Vulnerabilities": [{"Severity": "CRITICAL"}]}]}))
    assert check(report) == 1
    report.write_text(json.dumps({"Results": [{"Secrets": [{"RuleID": "synthetic"}]}]}))
    assert check(report) == 1
    report.write_text("{}")
    with pytest.raises(ValueError):
        check(report)


def test_provider_smoke_package_contains_only_synthetic_evidence() -> None:
    from scripts.p14_provider_smoke import EVIDENCE, package

    result = package()
    assert result.items[0].evidence_text == EVIDENCE
    assert result.items[0].page_number == 1
    assert result.items[0].structural_path is None


def test_endpoint_evaluator_maps_api_hits_without_labels() -> None:
    from scripts.p14_endpoint_evaluate import EndpointRunner, synthetic_docx

    assert is_zipfile(BytesIO(synthetic_docx("Synthetic pressure is 42 kPa.")))

    def response(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/projects/project-alpha/retrieval/lexical"
        assert request.headers["Authorization"] == "Bearer synthetic-token"
        assert json.loads(request.content)["query"] == "pressure"
        return httpx.Response(200, json={"hits": [{"document_id": "document-1"}]})

    with httpx.Client(
        transport=httpx.MockTransport(response), base_url="https://example.test"
    ) as client:
        runner = EndpointRunner(
            client,
            {"alpha": ("synthetic@example.com", "unused", "synthetic-token")},
            {"alpha": "project-alpha"},
            {"e01": "document-1"},
        )
        prediction = runner.predict("pressure", "alpha")
    assert prediction.ranking == ("e01",)
    assert prediction.refusal is False
