from __future__ import annotations

from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import Engine, select

from evidenceos.answering.provider import DeterministicMode, DeterministicProvider
from evidenceos.answering.schemas import QuestionSubmission
from evidenceos.answering.service import AnswerIdempotencyConflict, AnsweringService
from evidenceos.config import Settings
from evidenceos.domain.enums import AnswerState, RetrievalMethod
from evidenceos.indexing.embeddings import DeterministicEmbeddingProvider
from evidenceos.indexing.service import IndexingProcessor
from evidenceos.intake.services import IntakeService
from evidenceos.intake.storage import ObjectStorage
from evidenceos.persistence.models import (
    AnswerClaim,
    AnswerRequest,
    AnswerValidationResult,
    Citation,
    ClaimCitation,
    EvidencePackageItem,
    ModelInvocation,
    QuerySubquery,
    RetrievalRun,
)
from evidenceos.persistence.session import create_session_factory
from evidenceos.retrieval.service import RetrievalService
from evidenceos.security.errors import ResourceNotFound

from .test_p06_retrieval import seed

pytestmark = pytest.mark.integration


def _service(engine: Engine, mode: DeterministicMode = DeterministicMode.VALID):
    factory = create_session_factory(engine)
    principal, project, _, run = seed(factory, uuid4().hex, two_chunks=True)
    embedding = DeterministicEmbeddingProvider()
    IndexingProcessor(factory, embedding).process(run.id)
    intake = IntakeService(Settings(), factory, cast(ObjectStorage, object()))
    retrieval = RetrievalService(factory, intake, embedding)
    provider = DeterministicProvider(mode)
    return (
        AnsweringService(Settings(), factory, intake, retrieval, provider),
        factory,
        provider,
        principal,
        project,
    )


def test_grounded_answer_round_trip_persistence_context_and_idempotency(
    p02_engine: Engine,
) -> None:
    service, factory, provider, principal, project = _service(p02_engine)
    conversation = service.create_conversation(principal, project.id, "Synthetic", "p08")
    body = QuestionSubmission(
        question="What is the maximum pressure?",
        retrieval_configuration=RetrievalMethod.DENSE,
    )
    result = service.submit(principal, conversation.id, body, "p08-key", "p08")
    assert result.state == AnswerState.SUCCESS
    assert result.claims and result.citations
    assert result.citations[0].exact_quote == result.claims[0].text
    assert result.citations[0].page_number == 1
    assert result.model_snapshot == "p08-test-snapshot"
    assert provider.calls == 1

    replay = service.submit(principal, conversation.id, body, "p08-key", "p08-replay")
    assert replay.answer_id == result.answer_id and provider.calls == 1
    with pytest.raises(AnswerIdempotencyConflict):
        service.submit(
            principal,
            conversation.id,
            body.model_copy(update={"question": "What is inspected?"}),
            "p08-key",
            "p08-conflict",
        )
    context = service.citation_context(principal, result.citations[0].citation_id, "p08-context")
    assert context.quote == result.citations[0].exact_quote
    assert len(context.context_before) <= 300 and len(context.context_after) <= 300
    page = service.list_messages(principal, conversation.id, "p08-list", offset=0, limit=1)
    assert len(page.items) == 1 and page.has_more
    fetched = service.get_answer(principal, result.answer_id, "p08-get")
    assert fetched == replay

    with factory() as session:
        request = session.scalar(select(AnswerRequest).where(AnswerRequest.id == result.answer_id))
        assert request is None  # IDs are independent; prevents accidental coupling.
        assert session.scalar(select(AnswerClaim).where(AnswerClaim.answer_id == result.answer_id))
        assert session.scalar(select(Citation).where(Citation.answer_id == result.answer_id))
        assert session.scalar(
            select(ClaimCitation).join(Citation).where(Citation.answer_id == result.answer_id)
        )
        assert session.scalar(select(EvidencePackageItem).limit(1)) is not None
        assert session.scalar(
            select(ModelInvocation).where(ModelInvocation.provider == "deterministic-test")
        )
        assert session.scalar(
            select(AnswerValidationResult).where(
                AnswerValidationResult.answer_id == result.answer_id,
                AnswerValidationResult.valid.is_(True),
            )
        )
        run_row = session.scalar(
            select(RetrievalRun).where(RetrievalRun.message_id == result.user_message_id)
        )
        assert run_row is not None and run_row.query_text is None
        assert session.get(QuerySubquery, run_row.query_subquery_id) is not None


@pytest.mark.parametrize(
    ("mode", "state", "code", "calls"),
    [
        (
            DeterministicMode.UNSUPPORTED_CITATION,
            AnswerState.REFUSAL,
            "CITATION_VALIDATION_FAILED",
            1,
        ),
        (DeterministicMode.PROVIDER_REFUSAL, AnswerState.REFUSAL, "PROVIDER_REFUSAL", 1),
        (DeterministicMode.TRANSIENT_ERROR, AnswerState.SUCCESS, None, 2),
        (DeterministicMode.TIMEOUT, AnswerState.SUCCESS, None, 2),
        (DeterministicMode.MALFORMED, AnswerState.SUCCESS, None, 2),
        (DeterministicMode.SCHEMA_INVALID, AnswerState.SUCCESS, None, 2),
        (DeterministicMode.INCOMPLETE, AnswerState.SUCCESS, None, 2),
        (DeterministicMode.EXCESSIVE_TOKENS, AnswerState.FAILURE, "PROVIDER_FAILURE", 1),
    ],
)
def test_provider_failure_retry_and_safe_state(
    p02_engine: Engine,
    mode: DeterministicMode,
    state: AnswerState,
    code: str | None,
    calls: int,
) -> None:
    service, _, provider, principal, project = _service(p02_engine, mode)
    conversation = service.create_conversation(principal, project.id, None, f"p08-{mode}")
    result = service.submit(
        principal,
        conversation.id,
        QuestionSubmission(question="What is the maximum pressure?"),
        f"key-{mode}",
        f"p08-{mode}",
    )
    assert result.state == state and result.refusal_code == code
    assert provider.calls == calls
    assert result.retry_count <= 1


def test_follow_up_reretrieves_and_cross_tenant_access_is_non_disclosing(
    p02_engine: Engine,
) -> None:
    service, _, provider, principal, project = _service(p02_engine)
    foreign_service, _, _, foreign_principal, foreign_project = _service(p02_engine)
    conversation = service.create_conversation(principal, project.id, None, "p08")
    first = service.submit(
        principal,
        conversation.id,
        QuestionSubmission(question="What is the maximum pressure?"),
        "follow-1",
        "p08",
    )
    follow = service.submit(
        principal,
        conversation.id,
        QuestionSubmission(
            question="Where is that stated?", reply_to_message_id=first.assistant_message_id
        ),
        "follow-2",
        "p08",
    )
    assert follow.intent.value == "follow_up" and provider.calls == 2
    assert follow.answer_id != first.answer_id
    foreign_conversation = foreign_service.create_conversation(
        foreign_principal, foreign_project.id, None, "foreign"
    )
    with pytest.raises(ResourceNotFound):
        service.get_conversation(principal, foreign_conversation.id, "cross-tenant")
    with pytest.raises(ResourceNotFound):
        foreign_service.get_answer(foreign_principal, first.answer_id, "cross-tenant")


def test_question_evidence_and_provider_secret_are_not_logged(
    p02_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    service, _, _, principal, project = _service(p02_engine)
    conversation = service.create_conversation(principal, project.id, None, "p08-redaction")
    secret_marker = "synthetic-p08-provider-credential-marker"
    question_marker = "SENSITIVE-QUESTION-MARKER"

    with caplog.at_level("DEBUG"):
        result = service.submit(
            principal,
            conversation.id,
            QuestionSubmission(
                question=f"What is the maximum pressure? {question_marker} {secret_marker}"
            ),
            "p08-redaction-key",
            "p08-redaction-request",
        )

    assert result.state == AnswerState.SUCCESS
    assert question_marker not in caplog.text
    assert secret_marker not in caplog.text
    assert "The maximum pressure is 10 bar" not in caplog.text
