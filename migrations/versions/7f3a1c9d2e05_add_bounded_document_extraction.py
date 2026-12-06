"""add bounded document extraction

Revision ID: 7f3a1c9d2e05
Revises: 0ba390a88fb7
Create Date: 2026-09-02
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "7f3a1c9d2e05"
down_revision: str | None = "0ba390a88fb7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def tenant_columns() -> list[sa.Column]:
    return [sa.Column("organization_id", sa.UUID(), nullable=False), sa.Column("project_id", sa.UUID(), nullable=False)]


def identity_columns(updated: bool = False) -> list[sa.Column]:
    columns = [sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)]
    if updated:
        columns.append(sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False))
    return columns


def run_fk(table: str = "extraction_runs") -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["extraction_run_id", "organization_id", "project_id"], [f"{table}.id", f"{table}.organization_id", f"{table}.project_id"], ondelete="CASCADE")


def version_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["document_version_id", "organization_id", "project_id"], ["document_versions.id", "document_versions.organization_id", "document_versions.project_id"], ondelete="CASCADE")


def upgrade() -> None:
    op.execute("ALTER TYPE security_action ADD VALUE IF NOT EXISTS 'reprocess_extraction'")
    op.execute("ALTER TYPE security_action ADD VALUE IF NOT EXISTS 'extraction_completed'")
    op.create_table(
        "extraction_runs", *tenant_columns(),
        sa.Column("document_version_id", sa.UUID(), nullable=False),
        sa.Column("status", postgresql.ENUM(name="processing_status", create_type=False), nullable=False),
        sa.Column("active", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("parser_name", sa.String(100), nullable=False), sa.Column("parser_version", sa.String(300), nullable=False),
        sa.Column("configuration_fingerprint", sa.String(64), nullable=False), sa.Column("source_checksum_sha256", sa.String(64), nullable=False), sa.Column("canonical_hash", sa.String(64)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False), sa.Column("completed_at", sa.DateTime(timezone=True)), sa.Column("superseded_at", sa.DateTime(timezone=True)), sa.Column("error_code", sa.String(100)),
        *identity_columns(updated=True), version_fk(), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.CheckConstraint("configuration_fingerprint ~ '^[0-9a-f]{64}$'", name="configuration_fingerprint_format"), sa.CheckConstraint("source_checksum_sha256 ~ '^[0-9a-f]{64}$'", name="source_checksum_format"),
    )
    op.create_index("ix_extraction_runs_version_created", "extraction_runs", ["document_version_id", "created_at"])
    op.create_index("uq_extraction_runs_active_version", "extraction_runs", ["document_version_id"], unique=True, postgresql_where=sa.text("active"))
    op.add_column("pages", sa.Column("extraction_run_id", sa.UUID()))
    op.add_column("pages", sa.Column("native_text", sa.Text(), server_default="", nullable=False))
    op.add_column("pages", sa.Column("extraction_method", sa.String(20), server_default="native", nullable=False))
    op.add_column("pages", sa.Column("parser_version", sa.String(300), server_default="legacy", nullable=False))
    op.add_column("pages", sa.Column("width", sa.Float()))
    op.add_column("pages", sa.Column("height", sa.Float()))
    op.add_column("pages", sa.Column("rotation", sa.Integer(), server_default="0", nullable=False))
    op.add_column("pages", sa.Column("ocr_reason", sa.String(200)))
    op.add_column("pages", sa.Column("ocr_confidence", sa.Float()))
    op.add_column("pages", sa.Column("quality_state", sa.String(20), server_default="unknown", nullable=False))
    op.add_column("pages", sa.Column("warnings_json", postgresql.JSONB(), server_default="[]", nullable=False))
    op.create_foreign_key(op.f("fk_pages_extraction_run_id_organization_id_project_id_extraction_runs"), "pages", "extraction_runs", ["extraction_run_id", "organization_id", "project_id"], ["id", "organization_id", "project_id"], ondelete="CASCADE")
    op.create_table(
        "extraction_blocks", *tenant_columns(), sa.Column("document_version_id", sa.UUID(), nullable=False), sa.Column("extraction_run_id", sa.UUID(), nullable=False), sa.Column("page_id", sa.UUID()), sa.Column("page_number", sa.Integer()), sa.Column("structural_path", sa.String(1000)), sa.Column("source_locator", sa.String(1000), nullable=False), sa.Column("block_order", sa.Integer(), nullable=False), sa.Column("block_kind", sa.String(30), nullable=False), sa.Column("text", sa.Text(), nullable=False), sa.Column("original_text", sa.Text(), nullable=False), sa.Column("section_path_json", postgresql.JSONB(), server_default="[]", nullable=False), sa.Column("extraction_method", sa.String(20), nullable=False), sa.Column("parser_version", sa.String(300), nullable=False), sa.Column("bbox_json", postgresql.JSONB()), sa.Column("confidence", sa.Float()), sa.Column("quality_state", sa.String(20), nullable=False), sa.Column("warnings_json", postgresql.JSONB(), server_default="[]", nullable=False), *identity_columns(), run_fk(), version_fk(), sa.ForeignKeyConstraint(["page_id", "organization_id", "project_id"], ["pages.id", "pages.organization_id", "pages.project_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("extraction_run_id", "source_locator", "block_order"), sa.CheckConstraint("(page_number IS NOT NULL) <> (structural_path IS NOT NULL)", name="block_has_one_location")
    )
    op.create_index("ix_extraction_blocks_version_location", "extraction_blocks", ["document_version_id", "page_number", "structural_path"])
    op.create_table(
        "extracted_tables", *tenant_columns(), sa.Column("document_version_id", sa.UUID(), nullable=False), sa.Column("extraction_run_id", sa.UUID(), nullable=False), sa.Column("page_id", sa.UUID()), sa.Column("page_number", sa.Integer()), sa.Column("structural_path", sa.String(1000)), sa.Column("source_locator", sa.String(1000), nullable=False), sa.Column("table_order", sa.Integer(), nullable=False), sa.Column("rendered_text", sa.Text(), nullable=False), sa.Column("section_path_json", postgresql.JSONB(), server_default="[]", nullable=False), sa.Column("parser_version", sa.String(300), nullable=False), sa.Column("bbox_json", postgresql.JSONB()), sa.Column("warnings_json", postgresql.JSONB(), server_default="[]", nullable=False), *identity_columns(), run_fk(), version_fk(), sa.ForeignKeyConstraint(["page_id", "organization_id", "project_id"], ["pages.id", "pages.organization_id", "pages.project_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("id", "organization_id", "project_id"), sa.UniqueConstraint("extraction_run_id", "source_locator", "table_order"), sa.CheckConstraint("(page_number IS NOT NULL) <> (structural_path IS NOT NULL)", name="table_has_one_location")
    )
    op.create_index("ix_extracted_tables_version_location", "extracted_tables", ["document_version_id", "page_number", "structural_path"])
    op.create_table(
        "extracted_table_cells", *tenant_columns(), sa.Column("table_id", sa.UUID(), nullable=False), sa.Column("row_index", sa.Integer(), nullable=False), sa.Column("column_index", sa.Integer(), nullable=False), sa.Column("row_span", sa.Integer(), server_default="1", nullable=False), sa.Column("column_span", sa.Integer(), server_default="1", nullable=False), sa.Column("text", sa.Text(), nullable=False), sa.Column("bbox_json", postgresql.JSONB()), *identity_columns(), sa.ForeignKeyConstraint(["table_id", "organization_id", "project_id"], ["extracted_tables.id", "extracted_tables.organization_id", "extracted_tables.project_id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("table_id", "row_index", "column_index"), sa.CheckConstraint("row_index >= 0 AND column_index >= 0", name="cell_position_nonnegative"), sa.CheckConstraint("row_span > 0 AND column_span > 0", name="cell_span_positive")
    )
    op.create_table(
        "extraction_validation_reports", *tenant_columns(), sa.Column("document_version_id", sa.UUID(), nullable=False), sa.Column("extraction_run_id", sa.UUID(), nullable=False), sa.Column("parsed_pages", sa.Integer(), server_default="0", nullable=False), sa.Column("failed_pages", sa.Integer(), server_default="0", nullable=False), sa.Column("ocr_pages", sa.Integer(), server_default="0", nullable=False), sa.Column("table_count", sa.Integer(), server_default="0", nullable=False), sa.Column("block_count", sa.Integer(), server_default="0", nullable=False), sa.Column("empty_sections", sa.Integer(), server_default="0", nullable=False), sa.Column("warnings_json", postgresql.JSONB(), server_default="[]", nullable=False), sa.Column("metrics_json", postgresql.JSONB(), server_default="{}", nullable=False), sa.Column("terminal_error_code", sa.String(100)), *identity_columns(), run_fk(), version_fk(), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("extraction_run_id"), sa.CheckConstraint("parsed_pages >= 0 AND failed_pages >= 0 AND ocr_pages >= 0 AND table_count >= 0 AND block_count >= 0 AND empty_sections >= 0", name="report_counts_nonnegative")
    )
    op.execute("DROP FUNCTION enforce_ingestion_job_transition() CASCADE")
    op.execute("""
        CREATE FUNCTION enforce_ingestion_job_transition() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
        IF NEW.status <> OLD.status AND NOT ((OLD.status='queued' AND NEW.status IN ('running','failed','cancelled')) OR (OLD.status='running' AND NEW.status IN ('ready','needs_review','failed','cancelled')) OR (OLD.status IN ('failed','needs_review','ready') AND NEW.status='queued')) THEN RAISE EXCEPTION 'invalid ingestion job status transition: % -> %', OLD.status, NEW.status; END IF;
        IF OLD.status='queued' AND NEW.status='running' THEN IF NEW.attempt_count <> OLD.attempt_count + 1 THEN RAISE EXCEPTION 'running transition must increment attempt count once'; END IF;
        ELSIF OLD.status='ready' AND NEW.status='queued' THEN IF NEW.attempt_count <> 0 THEN RAISE EXCEPTION 'reprocessing must reset attempt count'; END IF;
        ELSIF NEW.attempt_count <> OLD.attempt_count THEN RAISE EXCEPTION 'attempt count changes only when processing starts or reprocessing resets'; END IF; RETURN NEW; END $$;
        CREATE TRIGGER trg_ingestion_jobs_state_machine BEFORE UPDATE ON ingestion_jobs FOR EACH ROW EXECUTE FUNCTION enforce_ingestion_job_transition();
    """)
    op.execute("DROP FUNCTION enforce_document_version_update() CASCADE")
    op.execute("""
        CREATE FUNCTION enforce_document_version_update() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
        IF (to_jsonb(NEW)-ARRAY['processing_status','status_changed_at'])<>(to_jsonb(OLD)-ARRAY['processing_status','status_changed_at']) THEN RAISE EXCEPTION 'document version identity is immutable'; END IF;
        IF NEW.processing_status=OLD.processing_status THEN IF NEW.status_changed_at<>OLD.status_changed_at THEN RAISE EXCEPTION 'status_changed_at changes only with processing_status'; END IF; RETURN NEW; END IF;
        IF NOT ((OLD.processing_status='pending' AND NEW.processing_status IN ('queued','cancelled')) OR (OLD.processing_status='queued' AND NEW.processing_status IN ('running','failed','cancelled')) OR (OLD.processing_status='running' AND NEW.processing_status IN ('ready','needs_review','failed','cancelled')) OR (OLD.processing_status='failed' AND NEW.processing_status='queued') OR (OLD.processing_status='needs_review' AND NEW.processing_status IN ('ready','queued')) OR (OLD.processing_status='ready' AND NEW.processing_status='queued')) THEN RAISE EXCEPTION 'invalid document version status transition: % -> %', OLD.processing_status,NEW.processing_status; END IF; NEW.status_changed_at:=now(); RETURN NEW; END $$;
        CREATE TRIGGER trg_document_versions_immutable BEFORE UPDATE ON document_versions FOR EACH ROW EXECUTE FUNCTION enforce_document_version_update();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_document_versions_immutable ON document_versions")
    op.execute("DROP TRIGGER IF EXISTS trg_ingestion_jobs_state_machine ON ingestion_jobs")
    op.drop_table("extraction_validation_reports")
    op.drop_table("extracted_table_cells")
    op.drop_index("ix_extracted_tables_version_location", table_name="extracted_tables")
    op.drop_table("extracted_tables")
    op.drop_index("ix_extraction_blocks_version_location", table_name="extraction_blocks")
    op.drop_table("extraction_blocks")
    op.drop_constraint(op.f("fk_pages_extraction_run_id_organization_id_project_id_extraction_runs"), "pages", type_="foreignkey")
    for column in ("warnings_json", "quality_state", "ocr_confidence", "ocr_reason", "rotation", "height", "width", "parser_version", "extraction_method", "native_text", "extraction_run_id"):
        op.drop_column("pages", column)
    op.drop_index("uq_extraction_runs_active_version", table_name="extraction_runs")
    op.drop_index("ix_extraction_runs_version_created", table_name="extraction_runs")
    op.drop_table("extraction_runs")
    op.execute("""
        CREATE OR REPLACE FUNCTION enforce_ingestion_job_transition() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
        IF NEW.status <> OLD.status AND NOT ((OLD.status='queued' AND NEW.status IN ('running','failed','cancelled')) OR (OLD.status='running' AND NEW.status IN ('ready','needs_review','failed','cancelled')) OR (OLD.status IN ('failed','needs_review') AND NEW.status='queued')) THEN RAISE EXCEPTION 'invalid ingestion job status transition: % -> %', OLD.status,NEW.status; END IF;
        IF OLD.status='queued' AND NEW.status='running' THEN IF NEW.attempt_count<>OLD.attempt_count+1 THEN RAISE EXCEPTION 'running transition must increment attempt count once'; END IF; ELSIF NEW.attempt_count<>OLD.attempt_count THEN RAISE EXCEPTION 'attempt count changes only when processing starts'; END IF; RETURN NEW; END $$;
        CREATE TRIGGER trg_ingestion_jobs_state_machine BEFORE UPDATE ON ingestion_jobs FOR EACH ROW EXECUTE FUNCTION enforce_ingestion_job_transition();
        CREATE OR REPLACE FUNCTION enforce_document_version_update() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
        IF (to_jsonb(NEW)-ARRAY['processing_status','status_changed_at'])<>(to_jsonb(OLD)-ARRAY['processing_status','status_changed_at']) THEN RAISE EXCEPTION 'document version identity is immutable'; END IF;
        IF NEW.processing_status=OLD.processing_status THEN IF NEW.status_changed_at<>OLD.status_changed_at THEN RAISE EXCEPTION 'status_changed_at changes only with processing_status'; END IF; RETURN NEW; END IF;
        IF NOT ((OLD.processing_status='pending' AND NEW.processing_status IN ('queued','cancelled')) OR (OLD.processing_status='queued' AND NEW.processing_status IN ('running','failed','cancelled')) OR (OLD.processing_status='running' AND NEW.processing_status IN ('ready','needs_review','failed','cancelled')) OR (OLD.processing_status='failed' AND NEW.processing_status='queued') OR (OLD.processing_status='needs_review' AND NEW.processing_status IN ('ready','queued'))) THEN RAISE EXCEPTION 'invalid document version status transition: % -> %',OLD.processing_status,NEW.processing_status; END IF; NEW.status_changed_at:=now(); RETURN NEW; END $$;
        CREATE TRIGGER trg_document_versions_immutable BEFORE UPDATE ON document_versions FOR EACH ROW EXECUTE FUNCTION enforce_document_version_update();
    """)
