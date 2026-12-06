"""Persist P11 deletion tombstones and retryable object cleanup.

Revision ID: e24d1a6f09b3
Revises: d91a8e73c204
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e24d1a6f09b3"
down_revision: str | None = "d91a8e73c204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "fk_security_audit_events_project_id_organization_id_projects",
        "security_audit_events",
        type_="foreignkey",
    )
    op.execute("ALTER TYPE security_action ADD VALUE IF NOT EXISTS 'delete_document_version'")
    op.execute("ALTER TYPE security_action ADD VALUE IF NOT EXISTS 'delete_project'")
    op.create_table(
        "deletion_tasks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_kind", sa.String(30), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_keys_json", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(20), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error_code", sa.String(100)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "target_kind IN ('project', 'document_version')", name="valid_target_kind"
        ),
        sa.CheckConstraint("status IN ('pending', 'completed', 'failed')", name="valid_status"),
        sa.CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        sa.UniqueConstraint("target_kind", "target_id"),
    )
    op.create_index("ix_deletion_tasks_pending", "deletion_tasks", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_deletion_tasks_pending", table_name="deletion_tasks")
    op.drop_table("deletion_tasks")
    op.create_foreign_key(
        "fk_security_audit_events_project_id_organization_id_projects",
        "security_audit_events",
        "projects",
        ["project_id", "organization_id"],
        ["id", "organization_id"],
        ondelete="SET NULL",
    )
    # PostgreSQL cannot remove individual enum values without rebuilding the type.
