"""Create the empty P01 migration baseline.

Revision ID: 0001_repository_foundation
Revises:
Create Date: 2026-08-31
"""

from collections.abc import Sequence

revision: str = "0001_repository_foundation"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Deliberately create no product tables; domain modelling begins in P02."""


def downgrade() -> None:
    """The empty foundation revision has no schema objects to remove."""
