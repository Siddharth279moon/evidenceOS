from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evidenceos.domain.enums import AnswerState, QueryIntent, RetrievalMethod
from evidenceos.retrieval.filters import RetrievalFilters


class IntentClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: QueryIntent
    classifier_type: Literal["rule", "model"]
    classifier_version: str
    decision_reason: str = Field(max_length=200)
    ambiguous: bool = False
    candidate_intents: tuple[QueryIntent, ...] = ()
    clarification_required: bool = False


class SubqueryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subquery_id: str = Field(pattern=r"^Q[1-4]$")
    query: str = Field(min_length=1, max_length=1000)
    purpose: str = Field(min_length=1, max_length=200)
    expected_evidence_role: str = Field(min_length=1, max_length=100)
    required_coverage: bool = True
    inherited_filters: RetrievalFilters
    maximum_evidence_items: int = Field(ge=1, le=20)


class QueryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parent_question: str = Field(min_length=1, max_length=2000)
    intent: QueryIntent
    subqueries: tuple[SubqueryPlan, ...] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def unique_nonblank_subqueries(self) -> QueryPlan:
        normalized = [item.query.strip().casefold() for item in self.subqueries]
        if any(not item for item in normalized) or len(set(normalized)) != len(normalized):
            raise ValueError("subqueries must be nonblank and unique")
        reference = self.subqueries[0].inherited_filters.canonical()
        if any(item.inherited_filters.canonical() != reference for item in self.subqueries):
            raise ValueError("every subquery must inherit identical authorization filters")
        return self


@dataclass(frozen=True)
class EvidenceBudgets:
    query_tokens: int = 500
    conversation_tokens: int = 1000
    total_evidence_tokens: int = 6000
    item_tokens: int = 800
    item_count: int = 16
    per_subquery: int = 5
    generation_tokens: int = 1200
    reserved_schema_tokens: int = 800


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str = Field(pattern=r"^E[1-9][0-9]*$")
    evidence_text: str = Field(min_length=1)
    context_prefix: str | None = None
    document_role: str
    version_ref: str
    page_number: int | None = Field(default=None, ge=1)
    structural_path: str | None = None
    section_path: tuple[str, ...] = ()
    extraction_method: str
    quality_state: str
    retrieval_rank: int = Field(ge=1)
    subquery_ids: tuple[str, ...] = Field(min_length=1)
    token_count: int = Field(ge=1)
    truncated: bool = False

    @model_validator(mode="after")
    def exactly_one_location(self) -> EvidenceItem:
        if (self.page_number is None) == (self.structural_path is None):
            raise ValueError("evidence requires exactly one PDF or DOCX location")
        return self


class ExcludedEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chunk_ref: str
    reason: Literal["duplicate", "item_budget", "total_budget", "per_subquery_budget"]


class EvidencePackage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: tuple[EvidenceItem, ...]
    considered_count: int = Field(ge=0)
    selected_count: int = Field(ge=0)
    token_count: int = Field(ge=0)
    truncated_count: int = Field(ge=0)
    deduplicated_count: int = Field(ge=0)
    subquery_coverage: dict[str, bool]
    excluded: tuple[ExcludedEvidence, ...] = ()


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str = Field(pattern=r"^E[1-9][0-9]*$")
    exact_quote: str = Field(min_length=1, max_length=4000)
    occurrence: int | None = Field(default=None, ge=1)


class ClaimProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_id: str = Field(pattern=r"^C[1-9][0-9]*$")
    text: str = Field(min_length=1, max_length=2000)
    claim_type: Literal[
        "fact", "location", "list_item", "comparison", "synthesis", "conflict", "revision"
    ]
    evidence: tuple[EvidenceReference, ...] = Field(min_length=1, max_length=8)
    subquery_id: str | None = Field(default=None, pattern=r"^Q[1-4]$")
    comparison_side: str | None = Field(default=None, max_length=100)
    uncertainty: str | None = Field(default=None, max_length=500)


class AnswerProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer_state: AnswerState
    intent: QueryIntent
    claims: tuple[ClaimProposal, ...] = Field(default=(), max_length=30)
    missing_information: tuple[str, ...] = Field(default=(), max_length=20)
    uncertainties: tuple[str, ...] = Field(default=(), max_length=20)
    clarification_question: str | None = Field(default=None, max_length=500)
    refusal_reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def state_contract(self) -> AnswerProposal:
        if self.answer_state == AnswerState.SUCCESS and not self.claims:
            raise ValueError("successful proposals require claims")
        if self.answer_state != AnswerState.SUCCESS and self.claims:
            raise ValueError("non-success proposals cannot contain factual claims")
        if self.answer_state == AnswerState.CLARIFICATION and not self.clarification_question:
            raise ValueError("clarification requires one question")
        if self.answer_state == AnswerState.REFUSAL and not self.refusal_reason:
            raise ValueError("refusal requires a reason")
        return self


class VerifiedCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citation_id: UUID | None = None
    ordinal: int = Field(ge=1)
    claim_id: str
    evidence_id: str
    quote: str
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    document_version_id: UUID
    chunk_id: UUID
    retrieval_hit_id: UUID | None = None
    page_number: int | None = None
    structural_path: str | None = None
    section_path: tuple[str, ...] = ()


class ValidationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valid: bool
    failure_codes: tuple[str, ...] = ()
    decisions: tuple[str, ...] = ()
    citations: tuple[VerifiedCitation, ...] = ()


class QuestionSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    filters: RetrievalFilters | None = None
    retrieval_configuration: RetrievalMethod = RetrievalMethod.DENSE
    reply_to_message_id: UUID | None = None


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=500)


class CitationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    citation_id: UUID
    ordinal: int
    claim_id: str
    exact_quote: str
    version_ref: str
    page_number: int | None
    structural_path: str | None
    section_path: tuple[str, ...]
    context_url: str


class ClaimResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    claim_id: str
    text: str
    claim_type: str
    subquery_id: str | None
    comparison_side: str | None
    uncertainty: str | None
    citations: tuple[CitationResponse, ...]


class TokenUsageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0


class AnswerResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer_id: UUID
    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID
    state: AnswerState
    rendered_answer: str
    claims: tuple[ClaimResponse, ...] = ()
    citations: tuple[CitationResponse, ...] = ()
    missing_information: tuple[str, ...] = ()
    uncertainties: tuple[str, ...] = ()
    clarification_question: str | None = None
    refusal_reason: str | None = None
    refusal_code: str | None = None
    intent: QueryIntent
    retrieval_configuration: RetrievalMethod
    prompt_version: str
    model_snapshot: str | None
    token_usage: TokenUsageResponse
    latency_ms: float = Field(ge=0)
    retry_count: int = Field(ge=0)
    fallback_used: bool = False


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_id: UUID
    created_by_user_id: UUID
    title: str | None


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    conversation_id: UUID
    role: str
    content: str
    reply_to_message_id: UUID | None = None


class MessagePage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: tuple[MessageResponse, ...]
    offset: int
    limit: int
    has_more: bool


class CitationContextResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citation_id: UUID
    document_version_id: UUID
    quote: str
    context_before: str
    context_after: str
    page_number: int | None
    structural_path: str | None
    section_path: tuple[str, ...]
