"""Persist W3C trace context across durable outbox dispatch.

Revision ID: b3e95dc4a102
Revises: e24d1a6f09b3
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3e95dc4a102"
down_revision: str | None = "e24d1a6f09b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ingestion_outbox", sa.Column("traceparent", sa.String(55)))
    op.add_column("indexing_outbox", sa.Column("traceparent", sa.String(55)))


def downgrade() -> None:
    op.drop_column("indexing_outbox", "traceparent")
    op.drop_column("ingestion_outbox", "traceparent")
