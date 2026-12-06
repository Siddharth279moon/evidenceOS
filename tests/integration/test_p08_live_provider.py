from __future__ import annotations

import os
from uuid import uuid4

import pytest

from evidenceos.answering.evidence import SubqueryResult, build_evidence_package
from evidenceos.answering.provider import OpenAIResponsesProvider
from evidenceos.answering.schemas import EvidenceBudgets
from evidenceos.domain.enums import AnswerState, QueryIntent, RetrievalMethod
from evidenceos.retrieval.service import SearchHit, SearchResult

pytestmark = [pytest.mark.integration, pytest.mark.live_provider]


def _credential() -> str:
    value = os.environ.get("EVIDENCEOS_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not value:
        pytest.skip("OpenAI provider credential is not configured")
    return value


def _synthetic_package():
    hit = SearchHit(
        rank=1,
        chunk_id=uuid4(),
        document_id=uuid4(),
        document_version_id=uuid4(),
        document_role="project_specification",
        evidence_text="Synthetic specification: the test pressure is exactly 42 kPa.",
        context_prefix="Synthetic clean-room verification",
        page_number=1,
        structural_path=None,
        section_path=("Synthetic",),
        extraction_method="native",
        quality_state="high",
        language="en",
        score=1.0,
        indexing_run_id=uuid4(),
    )
    result = SearchResult(
        uuid4(),
        RetrievalMethod.DENSE,
        (hit,),
        0,
        0,
        None,
        0,
        None,
        None,
        False,
        None,
        {},
        {},
    )
    return build_evidence_package((SubqueryResult("Q1", result),), EvidenceBudgets())


def test_live_structured_output_and_usage_with_synthetic_evidence() -> None:
    provider = OpenAIResponsesProvider(_credential(), max_retries=1)
    result = provider.generate(
        "What is the synthetic test pressure?", QueryIntent.DIRECT_FACT, _synthetic_package()
    )
    assert result.actual_model == "gpt-5.4-mini-2026-03-17"
    assert result.proposal.answer_state == AnswerState.SUCCESS
    assert result.proposal.claims and result.usage.total_tokens > 0


def test_live_insufficient_evidence_returns_non_success() -> None:
    provider = OpenAIResponsesProvider(_credential(), max_retries=1)
    empty = build_evidence_package((), EvidenceBudgets())
    result = provider.generate("What is the launch date?", QueryIntent.UNANSWERABLE, empty)
    assert result.proposal.answer_state in {AnswerState.REFUSAL, AnswerState.CLARIFICATION}
    assert result.usage.total_tokens > 0
