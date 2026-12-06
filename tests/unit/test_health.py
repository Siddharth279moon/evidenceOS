from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from evidenceos.api.app import create_app
from evidenceos.api.health import DependencyStatus, SystemReadinessChecker
from evidenceos.config import Settings


class FakeReadinessChecker:
    def __init__(self, dependencies: list[DependencyStatus]) -> None:
        self._dependencies = dependencies

    async def check(self) -> list[DependencyStatus]:
        return self._dependencies


def test_liveness_reports_process_alive() -> None:
    application = create_app(Settings(_env_file=None), FakeReadinessChecker([]))
    client = TestClient(application)

    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    paths = set(application.openapi()["paths"])
    assert {"/health/live", "/health/ready", "/auth/token", "/projects"} <= paths
    assert {
        "/projects/{project_id}/conversations",
        "/conversations/{conversation_id}",
        "/conversations/{conversation_id}/messages",
        "/answers/{answer_id}",
        "/citations/{citation_id}/context",
    } <= paths
    assert {
        "/projects/{project_id}/document-versions/{version_id}/requirements/extract",
        "/projects/{project_id}/requirements",
        "/projects/{project_id}/requirements/export",
        "/projects/{project_id}/requirements/reconciliation",
        "/projects/{project_id}/requirement-aliases",
        "/requirements/{requirement_id}",
        "/requirements/{requirement_id}/reviews",
    } <= paths


def test_readiness_reports_healthy_dependencies() -> None:
    dependencies = [
        DependencyStatus(name=name, status="available", detail="reachable")
        for name in ("postgres", "redis", "minio")
    ]
    client = TestClient(create_app(Settings(_env_file=None), FakeReadinessChecker(dependencies)))

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert len(response.json()["dependencies"]) == 3


def test_readiness_returns_structured_redacted_failure() -> None:
    dependencies = [
        DependencyStatus(name="postgres", status="available", detail="reachable"),
        DependencyStatus(name="redis", status="unavailable", detail="connection failed"),
        DependencyStatus(name="minio", status="available", detail="reachable"),
    ]
    client = TestClient(create_app(Settings(_env_file=None), FakeReadinessChecker(dependencies)))

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "dependencies": [item.model_dump() for item in dependencies],
    }
    assert "postgresql://" not in response.text


@pytest.mark.asyncio
async def test_dependency_check_timeout_is_bounded_and_redacted() -> None:
    settings = Settings(_env_file=None, dependency_timeout_seconds=0.01)
    checker = SystemReadinessChecker(settings)

    async def slow_operation() -> str:
        await asyncio.sleep(1)
        return "unexpected"

    result = await checker._bounded("slow-service", slow_operation)

    assert result == DependencyStatus(
        name="slow-service",
        status="unavailable",
        detail="check timed out",
    )
