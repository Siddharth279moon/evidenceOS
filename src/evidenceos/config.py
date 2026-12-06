from __future__ import annotations

from functools import lru_cache
from typing import Literal, Self
from urllib.parse import quote, urlparse

from pydantic import AnyHttpUrl, Field, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_AUTH_SIGNING_SECRET = "evidenceos-development-signing-secret-change-me-only"


class Settings(BaseSettings):
    """Validated settings for the P01 API and worker processes."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="EVIDENCEOS_",
        case_sensitive=False,
        extra="ignore",
    )

    environment: Literal["development", "test", "staging", "production"] = "development"
    postgres_dsn: SecretStr = SecretStr(
        "postgresql://evidenceos:evidenceos_dev_only@localhost:5432/evidenceos"
    )
    redis_url: RedisDsn = RedisDsn("redis://localhost:16379/0")
    db_host: str | None = None
    db_user: str | None = None
    db_password: SecretStr | None = None
    db_name: str = "evidenceos"
    redis_host: str | None = None
    redis_auth_token: SecretStr | None = None
    minio_health_url: AnyHttpUrl = AnyHttpUrl("http://localhost:9000/minio/health/ready")
    dependency_timeout_seconds: float = Field(default=2.0, gt=0.0, le=10.0)
    api_host: str = Field(default="127.0.0.1", min_length=1)
    api_port: int = Field(default=8000, ge=1, le=65535)
    otlp_http_endpoint: AnyHttpUrl | None = None
    registration_enabled: bool = True
    auth_signing_secret: SecretStr = SecretStr(DEFAULT_AUTH_SIGNING_SECRET)
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_issuer: str = Field(default="evidenceos-api", min_length=1, max_length=200)
    jwt_audience: str = Field(default="evidenceos-client", min_length=1, max_length=200)
    access_token_lifetime_seconds: int = Field(default=900, ge=60, le=3600)
    auth_clock_skew_seconds: int = Field(default=5, ge=0, le=60)
    password_min_length: int = Field(default=12, ge=8, le=128)
    password_max_length: int = Field(default=1024, ge=64, le=4096)
    object_storage_endpoint_url: AnyHttpUrl | None = AnyHttpUrl("http://localhost:9000")
    object_storage_use_iam: bool = False
    object_storage_region: str = Field(default="us-east-1", min_length=1, max_length=100)
    object_storage_access_key: SecretStr | None = SecretStr("evidenceos_dev_only")
    object_storage_secret_key: SecretStr | None = SecretStr("evidenceos_minio_dev_only")
    object_storage_bucket: str = Field(
        default="evidenceos-originals", pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$"
    )
    object_storage_secure: bool = False
    object_storage_connect_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    object_storage_read_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    object_storage_max_retries: int = Field(default=2, ge=0, le=5)
    upload_max_bytes: int = Field(default=25 * 1024 * 1024, ge=1024, le=1024**3)
    upload_spool_max_bytes: int = Field(default=1024 * 1024, ge=1024, le=64 * 1024**2)
    upload_filename_max_length: int = Field(default=255, ge=32, le=500)
    docx_max_entries: int = Field(default=2000, ge=2, le=10000)
    docx_max_uncompressed_bytes: int = Field(default=100 * 1024 * 1024, ge=1024)
    docx_max_entry_bytes: int = Field(default=25 * 1024 * 1024, ge=1024)
    docx_max_compression_ratio: float = Field(default=100.0, ge=1.0, le=1000.0)
    ingestion_max_attempts: int = Field(default=3, ge=1, le=10)
    deletion_cleanup_max_attempts: int = Field(default=10, ge=1, le=50)
    deletion_record_retention_days: int = Field(default=90, ge=1, le=3650)
    ingestion_soft_time_limit_seconds: int = Field(default=60, ge=5, le=3600)
    ingestion_hard_time_limit_seconds: int = Field(default=90, ge=10, le=7200)
    extraction_max_pdf_pages: int = Field(default=500, ge=1, le=5000)
    extraction_max_docx_blocks: int = Field(default=20_000, ge=1, le=100_000)
    extraction_max_tables: int = Field(default=2_000, ge=1, le=10_000)
    extraction_max_cells_per_table: int = Field(default=50_000, ge=1, le=500_000)
    extraction_max_ocr_pages: int = Field(default=50, ge=0, le=1000)
    extraction_max_ocr_pixels_per_page: int = Field(default=20_000_000, ge=100_000)
    extraction_max_ocr_total_pixels: int = Field(default=250_000_000, ge=100_000)
    extraction_ocr_timeout_seconds: int = Field(default=30, ge=1, le=300)
    extraction_native_text_min_chars: int = Field(default=24, ge=1, le=1000)
    extraction_native_text_min_words: int = Field(default=4, ge=1, le=100)
    embedding_batch_size: int = Field(default=16, ge=1, le=128)
    embedding_model_path: str | None = None
    retrieval_query_max_chars: int = Field(default=2000, ge=32, le=2000)
    retrieval_top_k_max: int = Field(default=50, ge=1, le=50)
    reranker_url: AnyHttpUrl = AnyHttpUrl("http://localhost:8081")
    reranker_timeout_seconds: float = Field(default=2.0, gt=0.0, le=10.0)
    reranker_candidate_limit: int = Field(default=20, ge=1, le=50)
    reranker_batch_size: int = Field(default=8, ge=1, le=32)
    reranker_concurrency: int = Field(default=1, ge=1, le=4)
    reranker_model_path: str | None = None
    openai_api_key: SecretStr | None = None
    generation_provider: Literal["openai", "unavailable"] = "openai"
    generation_model: str = Field(default="gpt-5.4-mini-2026-03-17", min_length=1, max_length=200)
    generation_timeout_seconds: float = Field(default=20.0, gt=0.0, le=120.0)
    generation_max_retries: int = Field(default=1, ge=0, le=1)
    generation_max_output_tokens: int = Field(default=1200, ge=128, le=4096)
    generation_query_max_tokens: int = Field(default=500, ge=32, le=2000)
    generation_conversation_max_tokens: int = Field(default=1000, ge=0, le=4000)
    generation_evidence_max_tokens: int = Field(default=6000, ge=256, le=16000)
    generation_evidence_item_max_tokens: int = Field(default=800, ge=64, le=4000)
    generation_evidence_item_max_count: int = Field(default=16, ge=1, le=50)
    generation_evidence_per_subquery: int = Field(default=5, ge=1, le=20)
    generation_reserved_schema_tokens: int = Field(default=800, ge=128, le=4096)

    @model_validator(mode="after")
    def validate_postgres_dsn(self) -> Self:
        if self.object_storage_use_iam:
            self.object_storage_endpoint_url = None
            self.object_storage_access_key = None
            self.object_storage_secret_key = None
            self.object_storage_secure = True
        if self.db_host is not None:
            if not self.db_user or self.db_password is None:
                raise ValueError("database host requires a user and runtime password")
            password = quote(self.db_password.get_secret_value(), safe="")
            username = quote(self.db_user, safe="")
            self.postgres_dsn = SecretStr(
                f"postgresql://{username}:{password}@{self.db_host}:5432/{self.db_name}?sslmode=require"
            )
        if self.redis_host is not None:
            if self.redis_auth_token is None:
                raise ValueError("Redis host requires a runtime authentication token")
            token = quote(self.redis_auth_token.get_secret_value(), safe="")
            self.redis_url = RedisDsn(f"rediss://:{token}@{self.redis_host}:6379/0")
        value = self.postgres_dsn.get_secret_value()
        parsed = urlparse(value)
        if parsed.scheme not in {"postgresql", "postgres"}:
            raise ValueError("postgres_dsn must use the postgresql scheme")
        if not parsed.hostname or not parsed.path.strip("/"):
            raise ValueError("postgres_dsn must include a host and database name")
        secret = self.auth_signing_secret.get_secret_value()
        if self.password_max_length <= self.password_min_length:
            raise ValueError("password_max_length must exceed password_min_length")
        if self.upload_spool_max_bytes > self.upload_max_bytes:
            raise ValueError("upload_spool_max_bytes must not exceed upload_max_bytes")
        if self.docx_max_entry_bytes > self.docx_max_uncompressed_bytes:
            raise ValueError("docx_max_entry_bytes must not exceed docx_max_uncompressed_bytes")
        if self.ingestion_hard_time_limit_seconds <= self.ingestion_soft_time_limit_seconds:
            raise ValueError("ingestion hard time limit must exceed soft time limit")
        if self.extraction_max_ocr_pixels_per_page > self.extraction_max_ocr_total_pixels:
            raise ValueError("OCR per-page pixel limit must not exceed total pixel limit")
        if self.generation_evidence_item_max_tokens > self.generation_evidence_max_tokens:
            raise ValueError("evidence item token limit must not exceed total evidence limit")
        if self.generation_reserved_schema_tokens >= self.generation_max_output_tokens:
            raise ValueError("reserved schema budget must be smaller than generation output budget")
        if self.environment in {"staging", "production"} and (
            secret == DEFAULT_AUTH_SIGNING_SECRET or len(secret) < 32
        ):
            raise ValueError("a non-default authentication signing secret is required")
        if self.environment == "staging":
            if not self.object_storage_use_iam:
                raise ValueError("staging must use task-role object storage credentials")
            if self.object_storage_endpoint_url is not None:
                raise ValueError("AWS environments must use the regional S3 endpoint")
            if (
                self.object_storage_access_key is not None
                or self.object_storage_secret_key is not None
            ):
                raise ValueError("AWS environments must use task-role credentials")
        return self


@lru_cache
def get_settings() -> Settings:
    """Load and cache process settings, failing startup on invalid values."""

    return Settings()
