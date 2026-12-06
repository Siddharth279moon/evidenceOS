from __future__ import annotations

import pytest
from pydantic import ValidationError

from evidenceos.config import Settings


def test_settings_have_safe_development_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.environment == "development"
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.dependency_timeout_seconds == 2.0
    assert "dev_only" in settings.postgres_dsn.get_secret_value()
    assert settings.generation_model == "gpt-5.4-mini-2026-03-17"
    assert settings.openai_api_key is None
    assert settings.generation_max_retries == 1
    assert settings.generation_evidence_item_max_tokens < settings.generation_evidence_max_tokens


def test_settings_accept_explicit_test_configuration() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn="postgresql://tester:test_only@db:5432/test_db",
        redis_url="redis://cache:6379/4",
        minio_health_url="http://objects:9000/minio/health/ready",
        dependency_timeout_seconds=0.5,
    )

    assert settings.environment == "test"
    assert settings.dependency_timeout_seconds == 0.5
    assert settings.redis_url.host == "cache"


def test_settings_load_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVIDENCEOS_API_PORT", "8123")
    monkeypatch.setenv("EVIDENCEOS_ENVIRONMENT", "test")

    settings = Settings(_env_file=None)

    assert settings.api_port == 8123
    assert settings.environment == "test"


def test_provider_key_is_typed_and_redacted() -> None:
    settings = Settings(_env_file=None, openai_api_key="synthetic-secret-for-redaction")
    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "synthetic-secret-for-redaction"
    assert "synthetic-secret-for-redaction" not in repr(settings)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("postgres_dsn", ""),
        ("postgres_dsn", "http://localhost/database"),
        ("redis_url", "not-a-url"),
        ("minio_health_url", "ftp://localhost/health"),
        ("dependency_timeout_seconds", 0),
        ("api_port", 70000),
    ],
)
def test_settings_reject_invalid_or_missing_required_values(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})
