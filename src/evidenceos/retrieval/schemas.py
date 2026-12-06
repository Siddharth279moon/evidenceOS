from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from evidenceos.domain.enums import IndexingStatus, RetrievalMethod
from evidenceos.retrieval.filters import RetrievalFilters


class RetrievalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    configuration: RetrievalMethod | None = None
    top_k: int = Field(default=10, ge=1, le=50)
    filters: RetrievalFilters | None = None
    allowed_document_version_ids: list[UUID] | None = Field(
        default=None, min_length=1, max_length=100
    )
    search_mode: Literal["exact", "hnsw"] = "exact"
    diagnostic_level: Literal["standard", "component"] = "standard"

    @field_validator("query")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value

    @field_validator("configuration")
    @classmethod
    def p07_configuration(cls, value: RetrievalMethod | None) -> RetrievalMethod | None:
        if value is not None and value not in {
            RetrievalMethod.LEXICAL,
            RetrievalMethod.DENSE,
            RetrievalMethod.FUSED,
            RetrievalMethod.FUSED_RERANKED,
        }:
            raise ValueError("configuration must be lexical, dense, fused, or fused_reranked")
        return value

    @model_validator(mode="after")
    def compatibility(self) -> RetrievalRequest:
        if self.allowed_document_version_ids is not None and self.filters is not None:
            raise ValueError("use filters instead of combining legacy allowed versions")
        return self

    def resolved_filters(self) -> RetrievalFilters:
        if self.allowed_document_version_ids is not None:
            return RetrievalFilters(document_version_ids=self.allowed_document_version_ids)
        return self.filters or RetrievalFilters()


class RetrievalHitResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    rank: int
    chunk_id: UUID
    document_id: UUID
    document_version_id: UUID
    document_role: str
    evidence_text: str
    context_prefix: str | None
    page_number: int | None
    structural_path: str | None
    section_path: tuple[str, ...]
    extraction_method: str
    quality_state: str
    language: str
    score: float
    lexical_rank: float | None
    cosine_distance: float | None
    cosine_similarity: float | None
    lexical_component_rank: int | None
    dense_component_rank: int | None
    lexical_rrf_contribution: float | None
    dense_rrf_contribution: float | None
    fused_score: float | None
    fused_rank: int | None
    reranker_score: float | None
    reranker_rank: int | None
    reranker_truncated: bool


class RetrievalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    retrieval_run_id: UUID
    method: RetrievalMethod
    hits: tuple[RetrievalHitResponse, ...]
    total_latency_ms: float
    query_embedding_latency_ms: float | None
    lexical_latency_ms: float | None
    dense_search_latency_ms: float | None
    fusion_latency_ms: float | None
    reranker_latency_ms: float | None
    fallback_used: bool
    fallback_category: str | None
    filters: dict[str, object]
    configuration: dict[str, Any]


class IndexingStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_version_id: UUID
    extraction_run_id: UUID
    status: IndexingStatus
    active: bool
    chunker_name: str
    chunker_version: str
    embedding_provider: str
    embedding_model: str
    embedding_revision: str
    embedding_dimension: int
    chunk_count: int
    embedded_chunk_count: int
    canonical_hash: str | None
    error_category: str | None
    error_code: str | None
