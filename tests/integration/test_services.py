from __future__ import annotations

import pytest

from evidenceos.api.health import SystemReadinessChecker
from evidenceos.config import Settings


@pytest.mark.integration
async def test_required_local_dependencies_are_ready() -> None:
    dependencies = await SystemReadinessChecker(Settings()).check()

    assert {item.name for item in dependencies} == {"postgres", "redis", "minio"}
    assert all(item.status == "available" for item in dependencies), dependencies
    postgres = next(item for item in dependencies if item.name == "postgres")
    assert "pgvector available" in postgres.detail
