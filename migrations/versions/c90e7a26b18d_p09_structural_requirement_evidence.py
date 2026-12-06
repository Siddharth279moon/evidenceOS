"""Support exact structural-path requirement evidence.

Revision ID: c90e7a26b18d
Revises: f84a2d1c907e
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c90e7a26b18d"
down_revision: str | None = "f84a2d1c907e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.alter_column("requirement_evidence", "page_id", existing_type=uuid, nullable=True)
    op.add_column("requirement_evidence", sa.Column("extraction_block_id", uuid, nullable=True))
    op.add_column("requirement_evidence", sa.Column("structural_path", sa.String(1000), nullable=True))
    op.create_foreign_key(
        "fk_req_evidence_block_tenant", "requirement_evidence", "extraction_blocks",
        ["extraction_block_id", "organization_id", "project_id"],
        ["id", "organization_id", "project_id"], ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_req_evidence_block_span", "requirement_evidence",
        ["requirement_id", "extraction_block_id", "char_start", "char_end"],
    )
    op.create_check_constraint(
        "ck_requirement_evidence_one_evidence_location", "requirement_evidence",
        "(page_id IS NOT NULL) <> (extraction_block_id IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_requirement_evidence_structural_path_matches_block", "requirement_evidence",
        "(extraction_block_id IS NULL) = (structural_path IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_requirement_evidence_structural_path_matches_block", "requirement_evidence",
        type_="check",
    )
    op.drop_constraint(
        "ck_requirement_evidence_one_evidence_location", "requirement_evidence", type_="check",
    )
    op.drop_constraint("uq_req_evidence_block_span", "requirement_evidence", type_="unique")
    op.drop_constraint("fk_req_evidence_block_tenant", "requirement_evidence", type_="foreignkey")
    op.drop_column("requirement_evidence", "structural_path")
    op.drop_column("requirement_evidence", "extraction_block_id")
    op.alter_column(
        "requirement_evidence", "page_id", existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
