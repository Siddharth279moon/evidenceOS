"""add P08 grounded answering

Revision ID: f84a2d1c907e
Revises: b71f8c24a903
Create Date: 2026-09-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f84a2d1c907e"
down_revision: str | None = "b71f8c24a903"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
QUERY_INTENT = postgresql.ENUM(
    "direct_fact", "location", "list", "comparison", "synthesis", "conflict",
    "missing_information", "revision", "follow_up", "unanswerable",
    name="query_intent", create_type=False,
)


def tenant_fk(local: list[str], remote: list[str], *, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(local, remote, ondelete=ondelete)


def upgrade() -> None:
    for value in ("create_conversation", "submit_question", "view_answer", "view_citation"):
        op.execute(f"ALTER TYPE security_action ADD VALUE IF NOT EXISTS '{value}'")

    op.add_column("messages", sa.Column("reply_to_message_id", UUID, nullable=True))
    op.create_foreign_key(
        "fk_messages_reply_parent",
        "messages", "messages",
        ["reply_to_message_id", "organization_id", "project_id"],
        ["id", "organization_id", "project_id"], ondelete="RESTRICT",
    )

    op.create_table(
        "answer_requests",
        sa.Column("organization_id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("conversation_id", UUID, nullable=False),
        sa.Column("user_message_id", UUID, nullable=False),
        sa.Column("created_by_user_id", UUID, nullable=False),
        sa.Column("operation", sa.String(50), server_default="answer", nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("state", sa.String(30), server_default="in_progress", nullable=False),
        sa.Column("prompt_policy_version", sa.String(100), nullable=False),
        sa.Column("safe_error_code", sa.String(100), nullable=True),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["conversation_id", "organization_id", "project_id"], ["conversations.id", "conversations.organization_id", "conversations.project_id"], ondelete="CASCADE"),
        tenant_fk(["user_message_id", "organization_id", "project_id"], ["messages.id", "messages.organization_id", "messages.project_id"], ondelete="CASCADE"),
        tenant_fk(["project_id", "organization_id", "created_by_user_id"], ["project_memberships.project_id", "project_memberships.organization_id", "project_memberships.user_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.UniqueConstraint("created_by_user_id", "organization_id", "project_id", "conversation_id", "operation", "idempotency_key", name="uq_answer_request_idempotency_scope"),
        sa.CheckConstraint("request_fingerprint ~ '^[0-9a-f]{64}$'", name="ck_answer_requests_answer_request_fingerprint_format"),
    )
    op.create_index("ix_answer_requests_project_state", "answer_requests", ["project_id", "state"])

    op.create_table(
        "query_plans",
        sa.Column("organization_id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("answer_request_id", UUID, nullable=False),
        sa.Column("intent", QUERY_INTENT, nullable=False),
        sa.Column("classifier_type", sa.String(20), nullable=False),
        sa.Column("classifier_version", sa.String(100), nullable=False),
        sa.Column("decision_reason", sa.String(200), nullable=False),
        sa.Column("ambiguous", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("candidate_intents_json", JSONB, server_default="[]", nullable=False),
        sa.Column("clarification_required", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("parent_question_hash", sa.String(64), nullable=False),
        sa.Column("inherited_filters_json", JSONB, server_default="{}", nullable=False),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["answer_request_id", "organization_id", "project_id"], ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.UniqueConstraint("answer_request_id"),
        sa.CheckConstraint("parent_question_hash ~ '^[0-9a-f]{64}$'", name="ck_query_plans_query_plan_hash_format"),
    )
    op.create_table(
        "query_subqueries",
        sa.Column("organization_id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("query_plan_id", UUID, nullable=False),
        sa.Column("local_id", sa.String(3), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("purpose", sa.String(200), nullable=False),
        sa.Column("expected_evidence_role", sa.String(100), nullable=False),
        sa.Column("required_coverage", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("inherited_filters_json", JSONB, server_default="{}", nullable=False),
        sa.Column("maximum_evidence_items", sa.Integer(), nullable=False),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["query_plan_id", "organization_id", "project_id"], ["query_plans.id", "query_plans.organization_id", "query_plans.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.UniqueConstraint("query_plan_id", "ordinal"),
        sa.UniqueConstraint("query_plan_id", "local_id"),
        sa.CheckConstraint("ordinal BETWEEN 1 AND 4", name="ck_query_subqueries_query_subquery_ordinal_bounded"),
        sa.CheckConstraint("maximum_evidence_items > 0", name="ck_query_subqueries_subquery_evidence_limit_positive"),
    )
    op.add_column("retrieval_runs", sa.Column("query_subquery_id", UUID, nullable=True))
    op.create_foreign_key(
        "fk_retrieval_runs_subquery",
        "retrieval_runs", "query_subqueries",
        ["query_subquery_id", "organization_id", "project_id"],
        ["id", "organization_id", "project_id"], ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_retrieval_hits_id_organization_id_project_id",
        "retrieval_hits",
        ["id", "organization_id", "project_id"],
    )

    op.create_table(
        "evidence_packages",
        sa.Column("organization_id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("answer_request_id", UUID, nullable=False),
        sa.Column("considered_count", sa.Integer(), nullable=False),
        sa.Column("selected_count", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("truncated_count", sa.Integer(), nullable=False),
        sa.Column("deduplicated_count", sa.Integer(), nullable=False),
        sa.Column("subquery_coverage_json", JSONB, nullable=False),
        sa.Column("dropped_items_json", JSONB, server_default="[]", nullable=False),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["answer_request_id", "organization_id", "project_id"], ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.UniqueConstraint("answer_request_id"),
        sa.CheckConstraint("considered_count >= selected_count AND selected_count >= 0", name="ck_evidence_packages_evidence_counts_valid"),
        sa.CheckConstraint("token_count >= 0", name="ck_evidence_packages_evidence_token_count_nonnegative"),
    )
    op.create_table(
        "evidence_package_items",
        sa.Column("organization_id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("evidence_package_id", UUID, nullable=False),
        sa.Column("retrieval_hit_id", UUID, nullable=False),
        sa.Column("chunk_id", UUID, nullable=False),
        sa.Column("evidence_id", sa.String(20), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("truncated", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("subquery_ids_json", JSONB, nullable=False),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["evidence_package_id", "organization_id", "project_id"], ["evidence_packages.id", "evidence_packages.organization_id", "evidence_packages.project_id"], ondelete="CASCADE"),
        tenant_fk(["retrieval_hit_id", "organization_id", "project_id"], ["retrieval_hits.id", "retrieval_hits.organization_id", "retrieval_hits.project_id"], ondelete="RESTRICT"),
        tenant_fk(["chunk_id", "organization_id", "project_id"], ["chunks.id", "chunks.organization_id", "chunks.project_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.UniqueConstraint("evidence_package_id", "evidence_id"),
        sa.UniqueConstraint("evidence_package_id", "ordinal"),
        sa.CheckConstraint("ordinal > 0 AND token_count > 0", name="ck_evidence_package_items_evidence_item_values_positive"),
    )
    op.create_table(
        "model_invocations",
        sa.Column("organization_id", UUID, nullable=False),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("answer_request_id", UUID, nullable=False),
        sa.Column("purpose", sa.String(50), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("model_snapshot", sa.String(200), nullable=False),
        sa.Column("prompt_version", sa.String(100), nullable=False),
        sa.Column("prompt_hash", sa.String(64), nullable=False),
        sa.Column("response_schema_version", sa.String(100), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cached_input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reasoning_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("latency_ms", sa.Float(), server_default="0", nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("provider_status", sa.String(50), nullable=False),
        sa.Column("safe_error_category", sa.String(100), nullable=True),
        sa.Column("provider_response_id", sa.String(200), nullable=True),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["answer_request_id", "organization_id", "project_id"], ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.CheckConstraint("input_tokens >= 0 AND output_tokens >= 0 AND total_tokens >= 0", name="ck_model_invocations_model_tokens_nonnegative"),
        sa.CheckConstraint("retry_count BETWEEN 0 AND 1", name="ck_model_invocations_model_retry_bounded"),
    )
    op.create_index("ix_model_invocations_request", "model_invocations", ["answer_request_id", "created_at"])

    for column in (
        sa.Column("assistant_message_id", UUID, nullable=True),
        sa.Column("answer_request_id", UUID, nullable=True),
        sa.Column("intent", QUERY_INTENT, nullable=True),
        sa.Column("prompt_version", sa.String(100), nullable=True),
        sa.Column("schema_version", sa.String(100), nullable=True),
        sa.Column("missing_information_json", JSONB, server_default="[]", nullable=False),
        sa.Column("uncertainties_json", JSONB, server_default="[]", nullable=False),
        sa.Column("clarification_question", sa.Text(), nullable=True),
        sa.Column("refusal_reason", sa.Text(), nullable=True),
        sa.Column("refusal_code", sa.String(100), nullable=True),
    ):
        op.add_column("answers", column)
    op.create_foreign_key("fk_answers_assistant_message", "answers", "messages", ["assistant_message_id", "organization_id", "project_id"], ["id", "organization_id", "project_id"], ondelete="CASCADE")
    op.create_foreign_key("fk_answers_answer_request", "answers", "answer_requests", ["answer_request_id", "organization_id", "project_id"], ["id", "organization_id", "project_id"], ondelete="CASCADE")
    op.create_unique_constraint("uq_answers_assistant_message_id", "answers", ["assistant_message_id"])
    op.create_unique_constraint("uq_answers_answer_request_id", "answers", ["answer_request_id"])

    op.alter_column("citations", "page_id", existing_type=UUID, nullable=True)
    for column in (
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("retrieval_hit_id", UUID, nullable=True),
        sa.Column("evidence_package_item_id", UUID, nullable=True),
        sa.Column("structural_path", sa.String(1000), nullable=True),
        sa.Column("section_path_json", JSONB, server_default="[]", nullable=False),
    ):
        op.add_column("citations", column)
    op.create_foreign_key("fk_citations_retrieval_hit", "citations", "retrieval_hits", ["retrieval_hit_id", "organization_id", "project_id"], ["id", "organization_id", "project_id"], ondelete="RESTRICT")
    op.create_foreign_key("fk_citations_package_item", "citations", "evidence_package_items", ["evidence_package_item_id", "organization_id", "project_id"], ["id", "organization_id", "project_id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_citations_citation_has_one_location", "citations", "(page_id IS NOT NULL) <> (structural_path IS NOT NULL)")
    op.create_unique_constraint(
        "uq_citations_id_organization_id_project_id",
        "citations",
        ["id", "organization_id", "project_id"],
    )

    op.create_table(
        "answer_claims",
        sa.Column("organization_id", UUID, nullable=False), sa.Column("project_id", UUID, nullable=False),
        sa.Column("answer_id", UUID, nullable=False), sa.Column("query_subquery_id", UUID, nullable=True),
        sa.Column("local_claim_id", sa.String(20), nullable=False), sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("claim_text", sa.Text(), nullable=False), sa.Column("claim_type", sa.String(30), nullable=False),
        sa.Column("comparison_side", sa.String(100), nullable=True), sa.Column("uncertainty", sa.Text(), nullable=True),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["answer_id", "organization_id", "project_id"], ["answers.id", "answers.organization_id", "answers.project_id"], ondelete="CASCADE"),
        tenant_fk(["query_subquery_id", "organization_id", "project_id"], ["query_subqueries.id", "query_subqueries.organization_id", "query_subqueries.project_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("id", "organization_id", "project_id"),
        sa.UniqueConstraint("answer_id", "local_claim_id"), sa.UniqueConstraint("answer_id", "ordinal"),
        sa.CheckConstraint("ordinal > 0", name="ck_answer_claims_answer_claim_ordinal_positive"),
    )
    op.create_table(
        "claim_citations",
        sa.Column("organization_id", UUID, nullable=False), sa.Column("project_id", UUID, nullable=False),
        sa.Column("answer_claim_id", UUID, nullable=False), sa.Column("citation_id", UUID, nullable=False),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["answer_claim_id", "organization_id", "project_id"], ["answer_claims.id", "answer_claims.organization_id", "answer_claims.project_id"], ondelete="CASCADE"),
        tenant_fk(["citation_id", "organization_id", "project_id"], ["citations.id", "citations.organization_id", "citations.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("answer_claim_id", "citation_id"), sa.UniqueConstraint("citation_id"),
    )
    op.create_table(
        "answer_validation_results",
        sa.Column("organization_id", UUID, nullable=False), sa.Column("project_id", UUID, nullable=False),
        sa.Column("answer_request_id", UUID, nullable=False), sa.Column("answer_id", UUID, nullable=True),
        sa.Column("validator_version", sa.String(100), nullable=False), sa.Column("valid", sa.Boolean(), nullable=False),
        sa.Column("failure_codes_json", JSONB, server_default="[]", nullable=False),
        sa.Column("decisions_json", JSONB, server_default="[]", nullable=False),
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        tenant_fk(["answer_request_id", "organization_id", "project_id"], ["answer_requests.id", "answer_requests.organization_id", "answer_requests.project_id"], ondelete="CASCADE"),
        tenant_fk(["answer_id", "organization_id", "project_id"], ["answers.id", "answers.organization_id", "answers.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("id", "organization_id", "project_id"),
    )
    op.create_index("ix_answer_validation_request", "answer_validation_results", ["answer_request_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_answer_validation_request", table_name="answer_validation_results")
    op.drop_table("answer_validation_results")
    op.drop_table("claim_citations")
    op.drop_table("answer_claims")
    op.drop_constraint("uq_citations_id_organization_id_project_id", "citations", type_="unique")
    op.drop_constraint("ck_citations_citation_has_one_location", "citations", type_="check")
    op.drop_constraint("fk_citations_package_item", "citations", type_="foreignkey")
    op.drop_constraint("fk_citations_retrieval_hit", "citations", type_="foreignkey")
    for name in ("section_path_json", "structural_path", "evidence_package_item_id", "retrieval_hit_id", "page_number"):
        op.drop_column("citations", name)
    op.alter_column("citations", "page_id", existing_type=UUID, nullable=False)
    op.drop_constraint("uq_answers_answer_request_id", "answers", type_="unique")
    op.drop_constraint("uq_answers_assistant_message_id", "answers", type_="unique")
    op.drop_constraint("fk_answers_answer_request", "answers", type_="foreignkey")
    op.drop_constraint("fk_answers_assistant_message", "answers", type_="foreignkey")
    for name in ("refusal_code", "refusal_reason", "clarification_question", "uncertainties_json", "missing_information_json", "schema_version", "prompt_version", "intent", "answer_request_id", "assistant_message_id"):
        op.drop_column("answers", name)
    op.drop_index("ix_model_invocations_request", table_name="model_invocations")
    op.drop_table("model_invocations")
    op.drop_table("evidence_package_items")
    op.drop_table("evidence_packages")
    op.drop_constraint(
        "uq_retrieval_hits_id_organization_id_project_id", "retrieval_hits", type_="unique"
    )
    op.drop_constraint("fk_retrieval_runs_subquery", "retrieval_runs", type_="foreignkey")
    op.drop_column("retrieval_runs", "query_subquery_id")
    op.drop_table("query_subqueries")
    op.drop_table("query_plans")
    op.drop_index("ix_answer_requests_project_state", table_name="answer_requests")
    op.drop_table("answer_requests")
    op.drop_constraint("fk_messages_reply_parent", "messages", type_="foreignkey")
    op.drop_column("messages", "reply_to_message_id")
