"""add P07 fusion, filter, and reranker diagnostics

Revision ID: b71f8c24a903
Revises: 92998648b7c5
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b71f8c24a903"
down_revision: Union[str, None] = "92998648b7c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE retrieval_method ADD VALUE IF NOT EXISTS 'fused'")
    op.execute("ALTER TYPE retrieval_method ADD VALUE IF NOT EXISTS 'fused_reranked'")
    op.add_column("retrieval_runs", sa.Column("filter_hash", sa.String(64)))
    op.add_column("retrieval_runs", sa.Column("lexical_latency_ms", sa.Float()))
    op.add_column("retrieval_runs", sa.Column("dense_search_latency_ms", sa.Float()))
    op.add_column("retrieval_runs", sa.Column("fusion_latency_ms", sa.Float()))
    op.add_column("retrieval_runs", sa.Column("reranker_latency_ms", sa.Float()))
    op.add_column(
        "retrieval_runs", sa.Column("fallback_used", sa.Boolean(), nullable=False,
                                      server_default=sa.text("false"))
    )
    op.add_column("retrieval_runs", sa.Column("fallback_category", sa.String(100)))
    op.create_check_constraint("retrieval_filter_hash_format", "retrieval_runs",
                               "filter_hash IS NULL OR filter_hash ~ '^[0-9a-f]{64}$'")
    for name, kind in (
        ("lexical_component_rank", sa.Integer()), ("dense_component_rank", sa.Integer()),
        ("lexical_rrf_contribution", sa.Float()), ("dense_rrf_contribution", sa.Float()),
        ("fused_score", sa.Float()), ("fused_rank", sa.Integer()),
        ("reranker_score", sa.Float()), ("reranker_rank", sa.Integer()),
    ):
        op.add_column("retrieval_hits", sa.Column(name, kind))


def downgrade() -> None:
    for name in (
        "reranker_rank", "reranker_score", "fused_rank", "fused_score",
        "dense_rrf_contribution", "lexical_rrf_contribution", "dense_component_rank",
        "lexical_component_rank",
    ):
        op.drop_column("retrieval_hits", name)
    op.drop_constraint("retrieval_filter_hash_format", "retrieval_runs", type_="check")
    for name in (
        "fallback_category", "fallback_used", "reranker_latency_ms", "fusion_latency_ms",
        "dense_search_latency_ms", "lexical_latency_ms", "filter_hash",
    ):
        op.drop_column("retrieval_runs", name)
    # PostgreSQL enum value removal is intentionally not attempted; it requires type replacement.
