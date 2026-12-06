from __future__ import annotations

# FastAPI intentionally declares dependency providers as default values.
# ruff: noqa: B008
from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status

from evidenceos.answering.schemas import (
    AnswerResponse,
    CitationContextResponse,
    ConversationCreate,
    ConversationResponse,
    MessagePage,
    QuestionSubmission,
)
from evidenceos.answering.service import AnsweringService
from evidenceos.security.context import AuthenticatedPrincipal


def build_answering_router(
    service: AnsweringService,
    principal_dependency: Callable[..., AuthenticatedPrincipal],
    request_id_provider: Callable[[Request], str],
) -> APIRouter:
    router = APIRouter(tags=["grounded answers"])

    @router.post(
        "/projects/{project_id}/conversations",
        response_model=ConversationResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def create_conversation(
        project_id: UUID,
        body: ConversationCreate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ConversationResponse:
        return service.create_conversation(
            principal, project_id, body.title, request_id_provider(request)
        )

    @router.get("/conversations/{conversation_id}", response_model=ConversationResponse)
    def get_conversation(
        conversation_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ConversationResponse:
        return service.get_conversation(principal, conversation_id, request_id_provider(request))

    @router.get("/conversations/{conversation_id}/messages", response_model=MessagePage)
    def list_messages(
        conversation_id: UUID,
        request: Request,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> MessagePage:
        return service.list_messages(
            principal,
            conversation_id,
            request_id_provider(request),
            offset=offset,
            limit=limit,
        )

    @router.post("/conversations/{conversation_id}/messages", response_model=AnswerResponse)
    def submit_question(
        conversation_id: UUID,
        body: QuestionSubmission,
        request: Request,
        idempotency_key: str = Header(min_length=1, max_length=200, alias="Idempotency-Key"),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> AnswerResponse:
        return service.submit(
            principal, conversation_id, body, idempotency_key, request_id_provider(request)
        )

    @router.get("/answers/{answer_id}", response_model=AnswerResponse)
    def get_answer(
        answer_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> AnswerResponse:
        return service.get_answer(principal, answer_id, request_id_provider(request))

    @router.get("/citations/{citation_id}/context", response_model=CitationContextResponse)
    def citation_context(
        citation_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> CitationContextResponse:
        return service.citation_context(principal, citation_id, request_id_provider(request))

    return router
