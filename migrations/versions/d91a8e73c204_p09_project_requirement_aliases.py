"""Add project-controlled requirement terminology aliases.

Revision ID: d91a8e73c204
Revises: c90e7a26b18d
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d91a8e73c204"
down_revision: str | None = "c90e7a26b18d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("requirement_aliases_json", postgresql.JSONB(),
                  server_default="{}", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("projects", "requirement_aliases_json")
