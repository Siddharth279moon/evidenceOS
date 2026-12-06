from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Protocol, cast
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field

from evidenceos.observability import traceparent

RERANKER_MODEL_ID = "cross-encoder/ms-marco-MiniLM-L6-v2"
RERANKER_REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"


@dataclass(frozen=True)
class RerankerDescription:
    provider: str
    model_id: str
    revision: str
    tokenizer_revision: str
    license: str
    maximum_sequence_tokens: int
    maximum_query_tokens: int
    maximum_context_tokens: int
    maximum_evidence_tokens: int
    batch_size: int
    candidate_limit: int
    scoring: str
    backend: str


@dataclass(frozen=True)
class RerankCandidate:
    chunk_id: UUID
    context_prefix: str | None
    evidence_text: str


@dataclass(frozen=True)
class RerankScore:
    chunk_id: UUID
    score: float
    original_query_tokens: int
    original_candidate_tokens: int
    scored_query_tokens: int
    scored_candidate_tokens: int
    truncated: bool


class Reranker(Protocol):
    def describe(self) -> RerankerDescription: ...
    def score(self, query: str, candidates: list[RerankCandidate]) -> list[RerankScore]: ...


class RerankerError(RuntimeError):
    category = "reranker_error"


class RerankerUnavailable(RerankerError):
    category = "unavailable"


class RerankerTimeout(RerankerError):
    category = "timeout"


class InvalidRerankerOutput(RerankerError):
    category = "invalid_output"


class CandidatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chunk_id: UUID
    context_prefix: str | None = Field(default=None, max_length=2000)
    evidence_text: str = Field(min_length=1, max_length=20000)


class ScoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=2000)
    candidates: list[CandidatePayload] = Field(min_length=1, max_length=50)


class ScorePayload(BaseModel):
    chunk_id: UUID
    score: float
    original_query_tokens: int
    original_candidate_tokens: int
    scored_query_tokens: int
    scored_candidate_tokens: int
    truncated: bool


class ScoreResponse(BaseModel):
    description: dict[str, object]
    scores: list[ScorePayload]


class DeterministicReranker:
    """Stable non-semantic scorer for tests and failure injection."""

    def __init__(self, scores: dict[UUID, float] | None = None) -> None:
        self.scores = scores or {}

    def describe(self) -> RerankerDescription:
        return RerankerDescription(
            "deterministic-test",
            "token-overlap",
            "1",
            "1",
            "test-only",
            512,
            128,
            64,
            317,
            8,
            20,
            "deterministic token overlap",
            "python",
        )

    def score(self, query: str, candidates: list[RerankCandidate]) -> list[RerankScore]:
        query_terms = set(query.lower().split())
        result = []
        for candidate in candidates:
            candidate_text = f"{candidate.context_prefix or ''} {candidate.evidence_text}".strip()
            candidate_terms = set(candidate_text.lower().split())
            score = self.scores.get(candidate.chunk_id, float(len(query_terms & candidate_terms)))
            result.append(
                RerankScore(
                    candidate.chunk_id,
                    score,
                    len(query_terms),
                    len(candidate_text.split()),
                    len(query_terms),
                    min(len(candidate_text.split()), 384),
                    len(candidate_text.split()) > 384,
                )
            )
        return result


class HttpRerankerClient:
    def __init__(self, base_url: str, *, timeout_seconds: float, candidate_limit: int) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.candidate_limit = candidate_limit

    def describe(self) -> RerankerDescription:
        return RerankerDescription(
            "internal-http",
            RERANKER_MODEL_ID,
            RERANKER_REVISION,
            RERANKER_REVISION,
            "apache-2.0",
            512,
            128,
            64,
            317,
            8,
            self.candidate_limit,
            "raw sequence-classification logit",
            "sentence-transformers/torch-cpu",
        )

    def score(self, query: str, candidates: list[RerankCandidate]) -> list[RerankScore]:
        if not candidates or len(candidates) > self.candidate_limit:
            raise InvalidRerankerOutput("candidate count outside configured bounds")
        request = ScoreRequest(
            query=query,
            candidates=[CandidatePayload(**asdict(candidate)) for candidate in candidates],
        )
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                parent = traceparent()
                response = client.post(
                    f"{self.base_url}/score",
                    json=request.model_dump(mode="json"),
                    headers={"traceparent": parent} if parent else {},
                )
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise RerankerTimeout("reranker request timed out") from exc
        except httpx.HTTPError as exc:
            raise RerankerUnavailable("reranker unavailable") from exc
        try:
            payload = ScoreResponse.model_validate(response.json())
        except Exception as exc:
            raise InvalidRerankerOutput("reranker response malformed") from exc
        result = [RerankScore(**item.model_dump()) for item in payload.scores]
        validate_scores(candidates, result)
        return result


def validate_scores(candidates: list[RerankCandidate], scores: list[RerankScore]) -> None:
    expected = [candidate.chunk_id for candidate in candidates]
    actual = [score.chunk_id for score in scores]
    if len(actual) != len(set(actual)) or actual != expected:
        raise InvalidRerankerOutput("reranker candidate IDs are missing, duplicated, or reordered")
    if not all(math.isfinite(score.score) for score in scores):
        raise InvalidRerankerOutput("reranker returned a non-finite score")
    if not all(
        score.original_query_tokens >= score.scored_query_tokens > 0
        and score.original_candidate_tokens >= score.scored_candidate_tokens > 0
        for score in scores
    ):
        raise InvalidRerankerOutput("reranker token diagnostics are invalid")


class CrossEncoderReranker:
    def __init__(self, model_path: str | None = None, *, batch_size: int = 8) -> None:
        import torch
        from sentence_transformers import CrossEncoder

        source = model_path or RERANKER_MODEL_ID
        self.model = (
            CrossEncoder(source, device="cpu", revision=RERANKER_REVISION, max_length=512)
            if model_path is None
            else CrossEncoder(source, device="cpu", max_length=512)
        )
        self.tokenizer = self.model.tokenizer
        self.identity = torch.nn.Identity()
        self.batch_size = batch_size

    def describe(self) -> RerankerDescription:
        return RerankerDescription(
            "sentence-transformers",
            RERANKER_MODEL_ID,
            RERANKER_REVISION,
            RERANKER_REVISION,
            "apache-2.0",
            512,
            128,
            64,
            317,
            self.batch_size,
            50,
            "raw sequence-classification logit",
            "sentence-transformers/torch-cpu",
        )

    def score(self, query: str, candidates: list[RerankCandidate]) -> list[RerankScore]:
        if not 1 <= len(candidates) <= 50:
            raise InvalidRerankerOutput("candidate count outside service bounds")
        query_text, original_query, query_count = self._bounded(query, 128)
        pairs: list[tuple[str, str]] = []
        diagnostics: list[tuple[int, int, bool]] = []
        for candidate in candidates:
            context_text, original_context, context_count = self._bounded(
                candidate.context_prefix or "", 64
            )
            evidence_text, original_evidence, evidence_count = self._bounded(
                candidate.evidence_text, 317
            )
            candidate_text = "\n".join(part for part in (context_text, evidence_text) if part)
            pairs.append((query_text, candidate_text))
            diagnostics.append(
                (
                    original_context + original_evidence,
                    context_count + evidence_count,
                    original_query > query_count
                    or original_context > context_count
                    or original_evidence > evidence_count,
                )
            )
        raw = self.model.predict(
            pairs,
            batch_size=self.batch_size,
            show_progress_bar=False,
            activation_fn=self.identity,
            convert_to_numpy=True,
        )
        values = cast(list[float], raw.reshape(-1).tolist())
        result = [
            RerankScore(
                candidate.chunk_id,
                float(score),
                original_query,
                diagnostics[index][0],
                query_count,
                diagnostics[index][1],
                diagnostics[index][2],
            )
            for index, (candidate, score) in enumerate(zip(candidates, values, strict=True))
        ]
        validate_scores(candidates, result)
        return result

    def _bounded(self, text: str, limit: int) -> tuple[str, int, int]:
        tokens = self.tokenizer.encode(text, add_special_tokens=False)
        bounded = tokens[:limit]
        return self.tokenizer.decode(bounded, skip_special_tokens=True), len(tokens), len(bounded)
