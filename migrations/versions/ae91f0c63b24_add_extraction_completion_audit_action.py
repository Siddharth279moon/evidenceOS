"""add extraction completion audit action

Revision ID: ae91f0c63b24
Revises: 7f3a1c9d2e05
Create Date: 2026-09-02
"""
from collections.abc import Sequence

from alembic import op

revision: str = "ae91f0c63b24"
down_revision: str | None = "7f3a1c9d2e05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE security_action ADD VALUE IF NOT EXISTS 'extraction_completed'")


def downgrade() -> None:
    # PostgreSQL enum values cannot be removed safely in-place. P03's later downgrade
    # rebuilds the complete security_action type when a full historical cycle is needed.
    pass
