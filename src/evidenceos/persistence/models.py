from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from evidenceos.domain.enums import (
    AnswerState,
    AuditOutcome,
    ConfidenceState,
    ConflictResolutionState,
    ConflictType,
    DocumentRole,
    EmbeddingStatus,
    EvaluationOutcome,
    EvaluationSplit,
    ExtractionMethod,
    FailureCategory,
    IndexingStatus,
    IngestionErrorCategory,
    MessageRole,
    OrganizationRole,
    ProcessingStatus,
    ProjectRole,
    QueryIntent,
    RequirementModality,
    RetrievalMethod,
    ReviewAction,
    ReviewState,
    RunStatus,
    SecurityAction,
    SessionRevocationReason,
    ValidationState,
)
from evidenceos.persistence.base import Base, CreatedAtMixin, UpdatedAtMixin, UUIDPrimaryKeyMixin
from evidenceos.persistence.vector import EMBEDDING_DIMENSION


def enum_type(enum: type[Any], name: str) -> Enum:
    return Enum(
        enum,
        name=name,
        native_enum=True,
        validate_strings=True,
        values_callable=lambda members: [member.value for member in members],
    )


class User(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    __table_args__ = (Index("uq_users_email_ci", func.lower(email), unique=True),)


class Organization(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "organizations"
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)


class OrganizationMembership(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "organization_memberships"
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[OrganizationRole] = mapped_column(
        enum_type(OrganizationRole, "organization_role"), nullable=False
    )
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id"),
        Index("ix_organization_memberships_user_id", "user_id"),
    )


class Project(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "projects"
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    requirement_aliases_json: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "slug"),
        Index("ix_projects_organization_id", "organization_id"),
    )


class ProjectMembership(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "project_memberships"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    role: Mapped[ProjectRole] = mapped_column(
        enum_type(ProjectRole, "project_role"), nullable=False
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "organization_id"],
            ["projects.id", "projects.organization_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_memberships.organization_id", "organization_memberships.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("project_id", "user_id"),
        UniqueConstraint("project_id", "organization_id", "user_id"),
        Index("ix_project_memberships_user_id", "user_id"),
    )


class Document(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "documents"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    role: Mapped[DocumentRole] = mapped_column(
        enum_type(DocumentRole, "document_role"), nullable=False
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "organization_id"],
            ["projects.id", "projects.organization_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        Index("ix_documents_project_id_role", "project_id", "role"),
    )


class DocumentVersion(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "document_versions"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    media_type: Mapped[str] = mapped_column(String(200), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(1000), nullable=False, unique=True)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    processing_status: Mapped[ProcessingStatus] = mapped_column(
        enum_type(ProcessingStatus, "processing_status"),
        nullable=False,
        default=ProcessingStatus.PENDING,
        server_default=ProcessingStatus.PENDING.value,
    )
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "organization_id", "project_id"],
            ["documents.id", "documents.organization_id", "documents.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("document_id", "version_number"),
        UniqueConstraint("document_id", "checksum_sha256"),
        CheckConstraint("version_number > 0", name="version_number_positive"),
        CheckConstraint("byte_size >= 0", name="byte_size_nonnegative"),
        CheckConstraint("checksum_sha256 ~ '^[0-9a-f]{64}$'", name="checksum_sha256_format"),
        Index("ix_document_versions_document_id_created_at", "document_id", "created_at"),
        Index(
            "ix_document_versions_project_id_processing_status", "project_id", "processing_status"
        ),
    )


class ExtractionRun(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "extraction_runs"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[ProcessingStatus] = mapped_column(
        enum_type(ProcessingStatus, "processing_status"), nullable=False
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    parser_name: Mapped[str] = mapped_column(String(100), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(300), nullable=False)
    configuration_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    source_checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_hash: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        CheckConstraint(
            "configuration_fingerprint ~ '^[0-9a-f]{64}$'", name="configuration_fingerprint_format"
        ),
        CheckConstraint("source_checksum_sha256 ~ '^[0-9a-f]{64}$'", name="source_checksum_format"),
        Index("ix_extraction_runs_version_created", "document_version_id", "created_at"),
        Index(
            "uq_extraction_runs_active_version",
            "document_version_id",
            unique=True,
            postgresql_where=text("active"),
        ),
    )


class Page(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "pages"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    native_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    extraction_method: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="native"
    )
    parser_version: Mapped[str] = mapped_column(
        String(300), nullable=False, server_default="legacy"
    )
    width: Mapped[float | None] = mapped_column(Float)
    height: Mapped[float | None] = mapped_column(Float)
    rotation: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    ocr_reason: Mapped[str | None] = mapped_column(String(200))
    ocr_confidence: Mapped[float | None] = mapped_column(Float)
    quality_state: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unknown")
    warnings_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["extraction_run_id", "organization_id", "project_id"],
            ["extraction_runs.id", "extraction_runs.organization_id", "extraction_runs.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("document_version_id", "page_number"),
        CheckConstraint("page_number > 0", name="page_number_positive"),
        Index("ix_pages_project_id_document_version_id", "project_id", "document_version_id"),
    )


class ExtractionBlock(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "extraction_blocks"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    page_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    page_number: Mapped[int | None] = mapped_column(Integer)
    structural_path: Mapped[str | None] = mapped_column(String(1000))
    source_locator: Mapped[str] = mapped_column(String(1000), nullable=False)
    block_order: Mapped[int] = mapped_column(Integer, nullable=False)
    block_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    section_path_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    extraction_method: Mapped[str] = mapped_column(String(20), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(300), nullable=False)
    bbox_json: Mapped[dict[str, float] | None] = mapped_column(JSONB)
    confidence: Mapped[float | None] = mapped_column(Float)
    quality_state: Mapped[str] = mapped_column(String(20), nullable=False)
    warnings_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["extraction_run_id", "organization_id", "project_id"],
            ["extraction_runs.id", "extraction_runs.organization_id", "extraction_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["page_id", "organization_id", "project_id"],
            ["pages.id", "pages.organization_id", "pages.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("extraction_run_id", "source_locator", "block_order"),
        CheckConstraint(
            "(page_number IS NOT NULL) <> (structural_path IS NOT NULL)",
            name="block_has_one_location",
        ),
        Index(
            "ix_extraction_blocks_version_location",
            "document_version_id",
            "page_number",
            "structural_path",
        ),
    )


class ExtractedTable(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "extracted_tables"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    page_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    page_number: Mapped[int | None] = mapped_column(Integer)
    structural_path: Mapped[str | None] = mapped_column(String(1000))
    source_locator: Mapped[str] = mapped_column(String(1000), nullable=False)
    table_order: Mapped[int] = mapped_column(Integer, nullable=False)
    rendered_text: Mapped[str] = mapped_column(Text, nullable=False)
    section_path_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    parser_version: Mapped[str] = mapped_column(String(300), nullable=False)
    bbox_json: Mapped[dict[str, float] | None] = mapped_column(JSONB)
    warnings_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["extraction_run_id", "organization_id", "project_id"],
            ["extraction_runs.id", "extraction_runs.organization_id", "extraction_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["page_id", "organization_id", "project_id"],
            ["pages.id", "pages.organization_id", "pages.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("extraction_run_id", "source_locator", "table_order"),
        CheckConstraint(
            "(page_number IS NOT NULL) <> (structural_path IS NOT NULL)",
            name="table_has_one_location",
        ),
        Index(
            "ix_extracted_tables_version_location",
            "document_version_id",
            "page_number",
            "structural_path",
        ),
    )


class ExtractedTableCell(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "extracted_table_cells"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    table_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    column_index: Mapped[int] = mapped_column(Integer, nullable=False)
    row_span: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    column_span: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    bbox_json: Mapped[dict[str, float] | None] = mapped_column(JSONB)
    __table_args__ = (
        ForeignKeyConstraint(
            ["table_id", "organization_id", "project_id"],
            [
                "extracted_tables.id",
                "extracted_tables.organization_id",
                "extracted_tables.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("table_id", "row_index", "column_index"),
        CheckConstraint("row_index >= 0 AND column_index >= 0", name="cell_position_nonnegative"),
        CheckConstraint("row_span > 0 AND column_span > 0", name="cell_span_positive"),
    )


class ExtractionValidationReport(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "extraction_validation_reports"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    parsed_pages: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed_pages: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    ocr_pages: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    table_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    block_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    empty_sections: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    warnings_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    metrics_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    terminal_error_code: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["extraction_run_id", "organization_id", "project_id"],
            ["extraction_runs.id", "extraction_runs.organization_id", "extraction_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("extraction_run_id"),
        CheckConstraint(
            "parsed_pages >= 0 AND failed_pages >= 0 AND ocr_pages >= 0 "
            "AND table_count >= 0 AND block_count >= 0 AND empty_sections >= 0",
            name="report_counts_nonnegative",
        ),
    )


class IndexingRun(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "indexing_runs"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[IndexingStatus] = mapped_column(
        enum_type(IndexingStatus, "indexing_status"), nullable=False, server_default="queued"
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    chunker_name: Mapped[str] = mapped_column(String(100), nullable=False)
    chunker_version: Mapped[str] = mapped_column(String(100), nullable=False)
    chunker_configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    chunker_configuration_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(100), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(300), nullable=False)
    embedding_revision: Mapped[str] = mapped_column(String(100), nullable=False)
    embedding_dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding_configuration_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    lexical_configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    index_configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    embedded_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_category: Mapped[str | None] = mapped_column(String(100))
    error_code: Mapped[str | None] = mapped_column(String(100))
    canonical_hash: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        ForeignKeyConstraint(
            ["extraction_run_id", "organization_id", "project_id"],
            ["extraction_runs.id", "extraction_runs.organization_id", "extraction_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        CheckConstraint("embedding_dimension = 768", name="embedding_dimension_768"),
        CheckConstraint(
            "chunker_configuration_fingerprint ~ '^[0-9a-f]{64}$'",
            name="chunker_configuration_fingerprint_format",
        ),
        CheckConstraint(
            "embedding_configuration_fingerprint ~ '^[0-9a-f]{64}$'",
            name="embedding_configuration_fingerprint_format",
        ),
        CheckConstraint(
            "canonical_hash IS NULL OR canonical_hash ~ '^[0-9a-f]{64}$'",
            name="indexing_canonical_hash_format",
        ),
        CheckConstraint("NOT active OR status = 'ready'", name="active_index_is_ready"),
        CheckConstraint(
            "chunk_count >= 0 AND embedded_chunk_count >= 0", name="index_counts_nonnegative"
        ),
        Index(
            "uq_indexing_runs_active_version",
            "document_version_id",
            unique=True,
            postgresql_where=text("active"),
        ),
        Index("ix_indexing_runs_version_created", "document_version_id", "created_at"),
    )


class IndexingOutbox(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "indexing_outbox"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    indexing_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    traceparent: Mapped[str | None] = mapped_column(String(55))
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    dispatch_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["indexing_run_id", "organization_id", "project_id"],
            ["indexing_runs.id", "indexing_runs.organization_id", "indexing_runs.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("indexing_run_id"),
        CheckConstraint("dispatch_attempts >= 0", name="indexing_dispatch_attempts_nonnegative"),
        Index("ix_indexing_outbox_pending", "available_at", "created_at"),
    )


class Chunk(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "chunks"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    indexing_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    page_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    page_number: Mapped[int | None] = mapped_column(Integer)
    structural_path: Mapped[str | None] = mapped_column(String(1000))
    section_path_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    context_prefix: Mapped[str | None] = mapped_column(Text)
    embedding_text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(20), nullable=False, server_default="en")
    evidence_token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    context_token_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    total_token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    character_count: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    chunker_version: Mapped[str] = mapped_column(String(100), nullable=False)
    configuration_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSION), nullable=True
    )
    embedding_model: Mapped[str | None] = mapped_column(String(300))
    embedding_revision: Mapped[str | None] = mapped_column(String(100))
    embedding_status: Mapped[EmbeddingStatus] = mapped_column(
        enum_type(EmbeddingStatus, "embedding_status"), nullable=False, server_default="pending"
    )
    lexical_vector: Mapped[Any | None] = mapped_column(TSVECTOR)
    extraction_method: Mapped[str] = mapped_column(String(20), nullable=False)
    quality_state: Mapped[str] = mapped_column(String(20), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["indexing_run_id", "organization_id", "project_id"],
            ["indexing_runs.id", "indexing_runs.organization_id", "indexing_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["extraction_run_id", "organization_id", "project_id"],
            ["extraction_runs.id", "extraction_runs.organization_id", "extraction_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["page_id", "organization_id", "project_id"],
            ["pages.id", "pages.organization_id", "pages.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("indexing_run_id", "chunk_index"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_nonnegative"),
        CheckConstraint("length(btrim(evidence_text)) > 0", name="evidence_text_nonempty"),
        CheckConstraint(
            "evidence_token_count > 0 AND context_token_count >= 0 AND total_token_count > 0",
            name="valid_token_counts",
        ),
        CheckConstraint(
            "character_count = length(evidence_text) AND character_count > 0",
            name="valid_character_count",
        ),
        CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_hash_format"),
        CheckConstraint(
            "configuration_fingerprint ~ '^[0-9a-f]{64}$'", name="chunk_configuration_hash_format"
        ),
        CheckConstraint(
            "embedding_status <> 'complete' OR (embedding IS NOT NULL "
            "AND embedding_model IS NOT NULL AND embedding_revision IS NOT NULL)",
            name="complete_embedding_metadata",
        ),
        Index("ix_chunks_project_id_document_version_id", "project_id", "document_version_id"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_lexical_vector_gin", "lexical_vector", postgresql_using="gin"),
    )


class ChunkBlockProvenance(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "chunk_block_provenance"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    extraction_block_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_order: Mapped[int] = mapped_column(Integer, nullable=False)
    source_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    source_char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    source_locator: Mapped[str] = mapped_column(String(1000), nullable=False)
    section_path_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    extraction_method: Mapped[str] = mapped_column(String(20), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["chunk_id", "organization_id", "project_id"],
            ["chunks.id", "chunks.organization_id", "chunks.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["extraction_block_id", "organization_id", "project_id"],
            [
                "extraction_blocks.id",
                "extraction_blocks.organization_id",
                "extraction_blocks.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("chunk_id", "source_order"),
        CheckConstraint(
            "source_char_start >= 0 AND source_char_end > source_char_start "
            "AND chunk_char_start >= 0 AND chunk_char_end > chunk_char_start",
            name="block_provenance_spans_valid",
        ),
    )


class ChunkTableProvenance(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "chunk_table_provenance"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    table_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_order: Mapped[int] = mapped_column(Integer, nullable=False)
    first_row: Mapped[int] = mapped_column(Integer, nullable=False)
    last_row: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    source_locator: Mapped[str] = mapped_column(String(1000), nullable=False)
    section_path_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    header_repeated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    __table_args__ = (
        ForeignKeyConstraint(
            ["chunk_id", "organization_id", "project_id"],
            ["chunks.id", "chunks.organization_id", "chunks.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["table_id", "organization_id", "project_id"],
            [
                "extracted_tables.id",
                "extracted_tables.organization_id",
                "extracted_tables.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("chunk_id", "source_order"),
        CheckConstraint(
            "first_row >= 0 AND last_row >= first_row "
            "AND chunk_char_start >= 0 AND chunk_char_end > chunk_char_start",
            name="table_provenance_spans_valid",
        ),
    )


class ChunkCellProvenance(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "chunk_cell_provenance"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    cell_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source_order: Mapped[int] = mapped_column(Integer, nullable=False)
    source_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    source_char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["chunk_id", "organization_id", "project_id"],
            ["chunks.id", "chunks.organization_id", "chunks.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["cell_id", "organization_id", "project_id"],
            [
                "extracted_table_cells.id",
                "extracted_table_cells.organization_id",
                "extracted_table_cells.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("chunk_id", "source_order"),
        CheckConstraint(
            "source_char_start >= 0 AND source_char_end >= source_char_start "
            "AND chunk_char_start >= 0 AND chunk_char_end >= chunk_char_start",
            name="cell_provenance_spans_valid",
        ),
    )


class IngestionJob(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "ingestion_jobs"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[ProcessingStatus] = mapped_column(
        enum_type(ProcessingStatus, "processing_status"), nullable=False, server_default="queued"
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    error_category: Mapped[IngestionErrorCategory | None] = mapped_column(
        enum_type(IngestionErrorCategory, "ingestion_error_category")
    )
    error_code: Mapped[str | None] = mapped_column(String(100))
    celery_task_id: Mapped[str | None] = mapped_column(String(100))
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    retry_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason_code: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("document_version_id"),
        CheckConstraint("attempt_count >= 0", name="attempt_count_nonnegative"),
        CheckConstraint("max_attempts > 0", name="max_attempts_positive"),
        CheckConstraint("attempt_count <= max_attempts", name="attempts_within_limit"),
        CheckConstraint(
            "cancelled_at IS NULL OR status = 'cancelled'", name="cancellation_consistent"
        ),
        CheckConstraint(
            "error_category IS NULL OR error_code IS NOT NULL", name="error_code_required"
        ),
        CheckConstraint(
            "completed_at IS NULL OR started_at IS NOT NULL OR status = 'cancelled'",
            name="completion_requires_start",
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at", name="valid_time_order"
        ),
        CheckConstraint(
            "(status = 'queued' AND started_at IS NULL AND completed_at IS NULL "
            "AND cancelled_at IS NULL) OR "
            "(status = 'running' AND started_at IS NOT NULL AND completed_at IS NULL "
            "AND cancelled_at IS NULL) OR "
            "(status IN ('ready', 'needs_review', 'failed') AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL AND cancelled_at IS NULL) OR "
            "(status = 'cancelled' AND completed_at IS NOT NULL AND cancelled_at IS NOT NULL)",
            name="state_timestamps_consistent",
        ),
        Index(
            "ix_ingestion_jobs_project_id_status_created_at", "project_id", "status", "created_at"
        ),
        Index("ix_ingestion_jobs_document_version_id", "document_version_id"),
    )


class UploadRequest(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "upload_requests"
    actor_user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(50), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    document_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    ingestion_job_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "organization_id"],
            ["projects.id", "projects.organization_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_id", "organization_id", "project_id"],
            ["documents.id", "documents.organization_id", "documents.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["ingestion_job_id", "organization_id", "project_id"],
            ["ingestion_jobs.id", "ingestion_jobs.organization_id", "ingestion_jobs.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "actor_user_id", "organization_id", "project_id", "operation", "idempotency_key"
        ),
        Index("ix_upload_requests_version_id", "document_version_id"),
    )


class IngestionOutbox(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "ingestion_outbox"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    ingestion_job_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    traceparent: Mapped[str | None] = mapped_column(String(55))
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    dispatch_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["ingestion_job_id", "organization_id", "project_id"],
            ["ingestion_jobs.id", "ingestion_jobs.organization_id", "ingestion_jobs.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("ingestion_job_id"),
        CheckConstraint("dispatch_attempts >= 0", name="dispatch_attempts_nonnegative"),
        Index("ix_ingestion_outbox_pending", "available_at", "created_at"),
    )


class Requirement(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "requirements"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    requirement_key: Mapped[str] = mapped_column(String(200), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str | None] = mapped_column(String(500))
    modality: Mapped[RequirementModality] = mapped_column(
        enum_type(RequirementModality, "requirement_modality"), nullable=False
    )
    normalized_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    unit: Mapped[str | None] = mapped_column(String(100))
    scope: Mapped[str | None] = mapped_column(Text)
    document_role: Mapped[DocumentRole] = mapped_column(
        enum_type(DocumentRole, "document_role"), nullable=False
    )
    extraction_method: Mapped[ExtractionMethod] = mapped_column(
        enum_type(ExtractionMethod, "extraction_method"), nullable=False
    )
    confidence: Mapped[ConfidenceState] = mapped_column(
        enum_type(ConfidenceState, "confidence_state"), nullable=False
    )
    validation_state: Mapped[ValidationState] = mapped_column(
        enum_type(ValidationState, "validation_state"), nullable=False, server_default="unvalidated"
    )
    review_state: Mapped[ReviewState] = mapped_column(
        enum_type(ReviewState, "review_state"), nullable=False, server_default="unreviewed"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("document_version_id", "requirement_key"),
        Index("ix_requirements_project_id_review_state", "project_id", "review_state"),
        Index(
            "ix_requirements_project_id_document_version_id", "project_id", "document_version_id"
        ),
    )


class RequirementEvidence(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "requirement_evidence"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    requirement_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    page_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    extraction_block_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    structural_path: Mapped[str | None] = mapped_column(String(1000))
    chunk_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["requirement_id", "organization_id", "project_id"],
            ["requirements.id", "requirements.organization_id", "requirements.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["page_id", "organization_id", "project_id"],
            ["pages.id", "pages.organization_id", "pages.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["extraction_block_id", "organization_id", "project_id"],
            [
                "extraction_blocks.id",
                "extraction_blocks.organization_id",
                "extraction_blocks.project_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["chunk_id", "organization_id", "project_id"],
            ["chunks.id", "chunks.organization_id", "chunks.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("requirement_id", "page_id", "char_start", "char_end"),
        UniqueConstraint(
            "requirement_id",
            "extraction_block_id",
            "char_start",
            "char_end",
            name="uq_req_evidence_block_span",
        ),
        CheckConstraint(
            "(page_id IS NOT NULL) <> (extraction_block_id IS NOT NULL)",
            name="one_evidence_location",
        ),
        CheckConstraint(
            "(extraction_block_id IS NULL) = (structural_path IS NULL)",
            name="structural_path_matches_block",
        ),
        CheckConstraint("char_start >= 0 AND char_end > char_start", name="valid_char_span"),
        Index("ix_requirement_evidence_project_id_requirement_id", "project_id", "requirement_id"),
    )


class RequirementConflict(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "requirement_conflicts"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    left_requirement_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    right_requirement_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    conflict_type: Mapped[ConflictType] = mapped_column(
        enum_type(ConflictType, "conflict_type"), nullable=False
    )
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    resolution_state: Mapped[ConflictResolutionState] = mapped_column(
        enum_type(ConflictResolutionState, "conflict_resolution_state"),
        nullable=False,
        server_default="open",
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["left_requirement_id", "organization_id", "project_id"],
            ["requirements.id", "requirements.organization_id", "requirements.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["right_requirement_id", "organization_id", "project_id"],
            ["requirements.id", "requirements.organization_id", "requirements.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("left_requirement_id", "right_requirement_id", "conflict_type"),
        CheckConstraint(
            "left_requirement_id < right_requirement_id", name="canonical_requirement_order"
        ),
        Index(
            "ix_requirement_conflicts_project_id_resolution_state", "project_id", "resolution_state"
        ),
    )


class ReviewEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "review_events"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    requirement_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    actor_user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    action: Mapped[ReviewAction] = mapped_column(
        enum_type(ReviewAction, "review_action"), nullable=False
    )
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after_state: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["requirement_id", "organization_id", "project_id"],
            ["requirements.id", "requirements.organization_id", "requirements.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["project_id", "organization_id", "actor_user_id"],
            [
                "project_memberships.project_id",
                "project_memberships.organization_id",
                "project_memberships.user_id",
            ],
            ondelete="RESTRICT",
        ),
        Index(
            "ix_review_events_project_id_requirement_id_created_at",
            "project_id",
            "requirement_id",
            "created_at",
        ),
    )


class Conversation(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "conversations"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    title: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "organization_id"],
            ["projects.id", "projects.organization_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["project_id", "organization_id", "created_by_user_id"],
            [
                "project_memberships.project_id",
                "project_memberships.organization_id",
                "project_memberships.user_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        Index("ix_conversations_project_id_created_at", "project_id", "created_at"),
    )


class Message(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "messages"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    role: Mapped[MessageRole] = mapped_column(
        enum_type(MessageRole, "message_role"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    reply_to_message_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "organization_id", "project_id"],
            ["conversations.id", "conversations.organization_id", "conversations.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["reply_to_message_id", "organization_id", "project_id"],
            ["messages.id", "messages.organization_id", "messages.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        Index("ix_messages_conversation_id_created_at", "conversation_id", "created_at"),
    )


class AnswerRequest(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "answer_requests"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    user_message_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(50), nullable=False, server_default="answer")
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    state: Mapped[str] = mapped_column(String(30), nullable=False, server_default="in_progress")
    prompt_policy_version: Mapped[str] = mapped_column(String(100), nullable=False)
    safe_error_code: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "organization_id", "project_id"],
            ["conversations.id", "conversations.organization_id", "conversations.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["user_message_id", "organization_id", "project_id"],
            ["messages.id", "messages.organization_id", "messages.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["project_id", "organization_id", "created_by_user_id"],
            [
                "project_memberships.project_id",
                "project_memberships.organization_id",
                "project_memberships.user_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint(
            "created_by_user_id",
            "organization_id",
            "project_id",
            "conversation_id",
            "operation",
            "idempotency_key",
            name="uq_answer_request_idempotency_scope",
        ),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'", name="answer_request_fingerprint_format"
        ),
        Index("ix_answer_requests_project_state", "project_id", "state"),
    )


class QueryPlanRecord(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "query_plans"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_request_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    intent: Mapped[QueryIntent] = mapped_column(
        enum_type(QueryIntent, "query_intent"), nullable=False
    )
    classifier_type: Mapped[str] = mapped_column(String(20), nullable=False)
    classifier_version: Mapped[str] = mapped_column(String(100), nullable=False)
    decision_reason: Mapped[str] = mapped_column(String(200), nullable=False)
    ambiguous: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    candidate_intents_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    clarification_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    parent_question_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    inherited_filters_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["answer_request_id", "organization_id", "project_id"],
            ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("answer_request_id"),
        CheckConstraint("parent_question_hash ~ '^[0-9a-f]{64}$'", name="query_plan_hash_format"),
    )


class QuerySubquery(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "query_subqueries"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    query_plan_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    local_id: Mapped[str] = mapped_column(String(3), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(String(200), nullable=False)
    expected_evidence_role: Mapped[str] = mapped_column(String(100), nullable=False)
    required_coverage: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    inherited_filters_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}"
    )
    maximum_evidence_items: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["query_plan_id", "organization_id", "project_id"],
            ["query_plans.id", "query_plans.organization_id", "query_plans.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("query_plan_id", "ordinal"),
        UniqueConstraint("query_plan_id", "local_id"),
        CheckConstraint("ordinal BETWEEN 1 AND 4", name="query_subquery_ordinal_bounded"),
        CheckConstraint("maximum_evidence_items > 0", name="subquery_evidence_limit_positive"),
    )


class RetrievalRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "retrieval_runs"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    message_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    indexing_run_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    query_subquery_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    query_text: Mapped[str | None] = mapped_column(Text)
    query_hash: Mapped[str | None] = mapped_column(String(64))
    intent: Mapped[QueryIntent] = mapped_column(
        enum_type(QueryIntent, "query_intent"), nullable=False
    )
    method: Mapped[RetrievalMethod] = mapped_column(
        enum_type(RetrievalMethod, "retrieval_method"), nullable=False
    )
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[RunStatus] = mapped_column(
        enum_type(RunStatus, "run_status"), nullable=False, server_default="queued"
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    top_k: Mapped[int | None] = mapped_column(Integer)
    total_latency_ms: Mapped[float | None] = mapped_column(Float)
    query_embedding_latency_ms: Mapped[float | None] = mapped_column(Float)
    filter_hash: Mapped[str | None] = mapped_column(String(64))
    lexical_latency_ms: Mapped[float | None] = mapped_column(Float)
    dense_search_latency_ms: Mapped[float | None] = mapped_column(Float)
    fusion_latency_ms: Mapped[float | None] = mapped_column(Float)
    reranker_latency_ms: Mapped[float | None] = mapped_column(Float)
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    fallback_category: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["indexing_run_id", "organization_id", "project_id"],
            ["indexing_runs.id", "indexing_runs.organization_id", "indexing_runs.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["query_subquery_id", "organization_id", "project_id"],
            [
                "query_subqueries.id",
                "query_subqueries.organization_id",
                "query_subqueries.project_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "organization_id"],
            ["projects.id", "projects.organization_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["message_id", "organization_id", "project_id"],
            ["messages.id", "messages.organization_id", "messages.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        CheckConstraint(
            "completed_at IS NULL OR status IN ('completed', 'failed', 'cancelled')",
            name="completion_requires_terminal_status",
        ),
        CheckConstraint(
            "query_hash IS NULL OR query_hash ~ '^[0-9a-f]{64}$'",
            name="retrieval_query_hash_format",
        ),
        CheckConstraint("top_k IS NULL OR top_k > 0", name="retrieval_top_k_positive"),
        CheckConstraint(
            "filter_hash IS NULL OR filter_hash ~ '^[0-9a-f]{64}$'",
            name="retrieval_filter_hash_format",
        ),
        Index("ix_retrieval_runs_project_id_created_at", "project_id", "created_at"),
        Index("ix_retrieval_runs_project_id_status", "project_id", "status"),
    )


class RetrievalHit(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "retrieval_hits"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    retrieval_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    lexical_rank: Mapped[float | None] = mapped_column(Float)
    cosine_distance: Mapped[float | None] = mapped_column(Float)
    cosine_similarity: Mapped[float | None] = mapped_column(Float)
    lexical_component_rank: Mapped[int | None] = mapped_column(Integer)
    dense_component_rank: Mapped[int | None] = mapped_column(Integer)
    lexical_rrf_contribution: Mapped[float | None] = mapped_column(Float)
    dense_rrf_contribution: Mapped[float | None] = mapped_column(Float)
    fused_score: Mapped[float | None] = mapped_column(Float)
    fused_rank: Mapped[int | None] = mapped_column(Integer)
    reranker_score: Mapped[float | None] = mapped_column(Float)
    reranker_rank: Mapped[int | None] = mapped_column(Integer)
    provenance_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    method: Mapped[RetrievalMethod] = mapped_column(
        enum_type(RetrievalMethod, "retrieval_method"), nullable=False
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["retrieval_run_id", "organization_id", "project_id"],
            ["retrieval_runs.id", "retrieval_runs.organization_id", "retrieval_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["chunk_id", "organization_id", "project_id"],
            ["chunks.id", "chunks.organization_id", "chunks.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("retrieval_run_id", "rank"),
        UniqueConstraint("retrieval_run_id", "chunk_id"),
        UniqueConstraint("id", "organization_id", "project_id"),
        CheckConstraint("rank > 0", name="rank_positive"),
        Index("ix_retrieval_hits_run_rank", "retrieval_run_id", "rank"),
    )


class EvidencePackageRecord(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "evidence_packages"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_request_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    considered_count: Mapped[int] = mapped_column(Integer, nullable=False)
    selected_count: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    truncated_count: Mapped[int] = mapped_column(Integer, nullable=False)
    deduplicated_count: Mapped[int] = mapped_column(Integer, nullable=False)
    subquery_coverage_json: Mapped[dict[str, bool]] = mapped_column(JSONB, nullable=False)
    dropped_items_json: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["answer_request_id", "organization_id", "project_id"],
            ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("answer_request_id"),
        CheckConstraint(
            "considered_count >= selected_count AND selected_count >= 0",
            name="evidence_counts_valid",
        ),
        CheckConstraint("token_count >= 0", name="evidence_token_count_nonnegative"),
    )


class EvidencePackageItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "evidence_package_items"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    evidence_package_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    retrieval_hit_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    chunk_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    evidence_id: Mapped[str] = mapped_column(String(20), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    subquery_ids_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["evidence_package_id", "organization_id", "project_id"],
            [
                "evidence_packages.id",
                "evidence_packages.organization_id",
                "evidence_packages.project_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["retrieval_hit_id", "organization_id", "project_id"],
            ["retrieval_hits.id", "retrieval_hits.organization_id", "retrieval_hits.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["chunk_id", "organization_id", "project_id"],
            ["chunks.id", "chunks.organization_id", "chunks.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("evidence_package_id", "evidence_id"),
        UniqueConstraint("evidence_package_id", "ordinal"),
        CheckConstraint("ordinal > 0 AND token_count > 0", name="evidence_item_values_positive"),
    )


class ModelInvocation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "model_invocations"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_request_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    purpose: Mapped[str] = mapped_column(String(50), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_schema_version: Mapped[str] = mapped_column(String(100), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cached_input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    reasoning_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    provider_status: Mapped[str] = mapped_column(String(50), nullable=False)
    safe_error_category: Mapped[str | None] = mapped_column(String(100))
    provider_response_id: Mapped[str | None] = mapped_column(String(200))
    __table_args__ = (
        ForeignKeyConstraint(
            ["answer_request_id", "organization_id", "project_id"],
            ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND total_tokens >= 0",
            name="model_tokens_nonnegative",
        ),
        CheckConstraint("retry_count BETWEEN 0 AND 1", name="model_retry_bounded"),
        Index("ix_model_invocations_request", "answer_request_id", "created_at"),
    )


class Answer(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "answers"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    message_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    assistant_message_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    answer_request_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    retrieval_run_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    state: Mapped[AnswerState] = mapped_column(
        enum_type(AnswerState, "answer_state"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(200))
    intent: Mapped[QueryIntent | None] = mapped_column(enum_type(QueryIntent, "query_intent"))
    prompt_version: Mapped[str | None] = mapped_column(String(100))
    schema_version: Mapped[str | None] = mapped_column(String(100))
    missing_information_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    uncertainties_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    clarification_question: Mapped[str | None] = mapped_column(Text)
    refusal_reason: Mapped[str | None] = mapped_column(Text)
    refusal_code: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        ForeignKeyConstraint(
            ["message_id", "organization_id", "project_id"],
            ["messages.id", "messages.organization_id", "messages.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["assistant_message_id", "organization_id", "project_id"],
            ["messages.id", "messages.organization_id", "messages.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["answer_request_id", "organization_id", "project_id"],
            ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["retrieval_run_id", "organization_id", "project_id"],
            ["retrieval_runs.id", "retrieval_runs.organization_id", "retrieval_runs.project_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("message_id"),
        UniqueConstraint("assistant_message_id"),
        UniqueConstraint("answer_request_id"),
        Index("ix_answers_project_id_created_at", "project_id", "created_at"),
    )


class Citation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "citations"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    page_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    page_number: Mapped[int | None] = mapped_column(Integer)
    chunk_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    retrieval_hit_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    evidence_package_item_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    structural_path: Mapped[str | None] = mapped_column(String(1000))
    section_path_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["answer_id", "organization_id", "project_id"],
            ["answers.id", "answers.organization_id", "answers.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "organization_id", "project_id"],
            [
                "document_versions.id",
                "document_versions.organization_id",
                "document_versions.project_id",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["page_id", "organization_id", "project_id"],
            ["pages.id", "pages.organization_id", "pages.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["chunk_id", "organization_id", "project_id"],
            ["chunks.id", "chunks.organization_id", "chunks.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["retrieval_hit_id", "organization_id", "project_id"],
            ["retrieval_hits.id", "retrieval_hits.organization_id", "retrieval_hits.project_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["evidence_package_item_id", "organization_id", "project_id"],
            [
                "evidence_package_items.id",
                "evidence_package_items.organization_id",
                "evidence_package_items.project_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("answer_id", "ordinal"),
        CheckConstraint("ordinal > 0", name="ordinal_positive"),
        CheckConstraint("char_start >= 0 AND char_end > char_start", name="valid_char_span"),
        CheckConstraint(
            "(page_id IS NOT NULL) <> (structural_path IS NOT NULL)",
            name="citation_has_one_location",
        ),
        Index("ix_citations_answer_id_ordinal", "answer_id", "ordinal"),
    )


class AnswerClaim(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "answer_claims"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    query_subquery_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    local_claim_id: Mapped[str] = mapped_column(String(20), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    claim_type: Mapped[str] = mapped_column(String(30), nullable=False)
    comparison_side: Mapped[str | None] = mapped_column(String(100))
    uncertainty: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["answer_id", "organization_id", "project_id"],
            ["answers.id", "answers.organization_id", "answers.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["query_subquery_id", "organization_id", "project_id"],
            [
                "query_subqueries.id",
                "query_subqueries.organization_id",
                "query_subqueries.project_id",
            ],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("answer_id", "local_claim_id"),
        UniqueConstraint("answer_id", "ordinal"),
        CheckConstraint("ordinal > 0", name="answer_claim_ordinal_positive"),
    )


class ClaimCitation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "claim_citations"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_claim_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    citation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["answer_claim_id", "organization_id", "project_id"],
            ["answer_claims.id", "answer_claims.organization_id", "answer_claims.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["citation_id", "organization_id", "project_id"],
            ["citations.id", "citations.organization_id", "citations.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("answer_claim_id", "citation_id"),
        UniqueConstraint("citation_id"),
    )


class AnswerValidationResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "answer_validation_results"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_request_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    answer_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    validator_version: Mapped[str] = mapped_column(String(100), nullable=False)
    valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    failure_codes_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    decisions_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default="[]")
    __table_args__ = (
        ForeignKeyConstraint(
            ["answer_request_id", "organization_id", "project_id"],
            ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["answer_id", "organization_id", "project_id"],
            ["answers.id", "answers.organization_id", "answers.project_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        Index("ix_answer_validation_request", "answer_request_id", "created_at"),
    )


class EvaluationDataset(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "evaluation_datasets"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "organization_id"],
            ["projects.id", "projects.organization_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("project_id", "name", "version"),
        CheckConstraint("version > 0", name="version_positive"),
        Index("ix_evaluation_datasets_project_id_name", "project_id", "name"),
    )


class EvaluationCase(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "evaluation_cases"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    case_key: Mapped[str] = mapped_column(String(200), nullable=False)
    split: Mapped[EvaluationSplit] = mapped_column(
        enum_type(EvaluationSplit, "evaluation_split"), nullable=False
    )
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "organization_id", "project_id"],
            [
                "evaluation_datasets.id",
                "evaluation_datasets.organization_id",
                "evaluation_datasets.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        UniqueConstraint("dataset_id", "case_key"),
        Index("ix_evaluation_cases_dataset_id_split", "dataset_id", "split"),
    )


class EvaluationRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "evaluation_runs"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    status: Mapped[RunStatus] = mapped_column(
        enum_type(RunStatus, "run_status"), nullable=False, server_default="queued"
    )
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    aggregate_metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "organization_id", "project_id"],
            [
                "evaluation_datasets.id",
                "evaluation_datasets.organization_id",
                "evaluation_datasets.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "organization_id", "project_id"),
        CheckConstraint(
            "completed_at IS NULL OR started_at IS NOT NULL", name="completion_requires_start"
        ),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at", name="valid_time_order"
        ),
        Index(
            "ix_evaluation_runs_project_id_status_created_at", "project_id", "status", "created_at"
        ),
    )


class EvaluationResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "evaluation_results"
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    evaluation_run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    evaluation_case_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    outcome: Mapped[EvaluationOutcome] = mapped_column(
        enum_type(EvaluationOutcome, "evaluation_outcome"), nullable=False
    )
    failure_category: Mapped[FailureCategory | None] = mapped_column(
        enum_type(FailureCategory, "failure_category")
    )
    score: Mapped[float | None] = mapped_column(Float)
    metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["evaluation_run_id", "organization_id", "project_id"],
            ["evaluation_runs.id", "evaluation_runs.organization_id", "evaluation_runs.project_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["evaluation_case_id", "organization_id", "project_id"],
            [
                "evaluation_cases.id",
                "evaluation_cases.organization_id",
                "evaluation_cases.project_id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("evaluation_run_id", "evaluation_case_id"),
        CheckConstraint("score IS NULL OR (score >= 0 AND score <= 1)", name="score_unit_interval"),
        Index("ix_evaluation_results_run_outcome", "evaluation_run_id", "outcome"),
    )


class PasswordCredential(CreatedAtMixin, UpdatedAtMixin, Base):
    __tablename__ = "password_credentials"
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    algorithm: Mapped[str] = mapped_column(String(50), nullable=False, server_default="argon2id")
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuthenticationSession(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "authentication_sessions"
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocation_reason: Mapped[SessionRevocationReason | None] = mapped_column(
        enum_type(SessionRevocationReason, "session_revocation_reason")
    )
    client_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expiration_after_creation"),
        CheckConstraint(
            "(revoked_at IS NULL) = (revocation_reason IS NULL)",
            name="revocation_fields_consistent",
        ),
        Index("ix_authentication_sessions_user_id", "user_id"),
        Index("ix_authentication_sessions_expires_at", "expires_at"),
        Index(
            "ix_authentication_sessions_active",
            "user_id",
            "expires_at",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class SecurityAuditEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "security_audit_events"
    actor_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    organization_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="SET NULL")
    )
    project_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    action: Mapped[SecurityAction] = mapped_column(
        enum_type(SecurityAction, "security_action"), nullable=False
    )
    resource_type: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    outcome: Mapped[AuditOutcome] = mapped_column(
        enum_type(AuditOutcome, "audit_outcome"), nullable=False
    )
    reason_code: Mapped[str] = mapped_column(String(100), nullable=False)
    request_id: Mapped[str] = mapped_column(String(100), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    __table_args__ = (
        Index("ix_security_audit_events_actor_created_at", "actor_user_id", "created_at"),
        Index(
            "ix_security_audit_events_organization_created_at",
            "organization_id",
            "created_at",
        ),
        Index("ix_security_audit_events_request_id", "request_id"),
    )


class DeletionTask(UUIDPrimaryKeyMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """FK-free tombstone/outbox, retained after the target row is removed."""

    __tablename__ = "deletion_tasks"
    actor_user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    project_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    target_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    target_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    object_keys_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("target_kind", "target_id"),
        CheckConstraint("target_kind IN ('project', 'document_version')", name="valid_target_kind"),
        CheckConstraint("status IN ('pending', 'completed', 'failed')", name="valid_status"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        Index("ix_deletion_tasks_pending", "status", "created_at"),
    )
