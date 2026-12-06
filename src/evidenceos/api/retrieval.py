from __future__ import annotations

# FastAPI intentionally declares dependency providers as default values.
# ruff: noqa: B008
from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from evidenceos.indexing.service import IndexingService
from evidenceos.retrieval.schemas import IndexingStatusResponse, RetrievalRequest, RetrievalResponse
from evidenceos.retrieval.service import RetrievalService
from evidenceos.security.context import AuthenticatedPrincipal


def build_retrieval_router(
    retrieval: RetrievalService,
    indexing: IndexingService,
    principal_dependency: Callable[..., AuthenticatedPrincipal],
    request_id_provider: Callable[[Request], str],
) -> APIRouter:
    router = APIRouter(tags=["retrieval"])

    @router.post("/projects/{project_id}/retrieval/search", response_model=RetrievalResponse)
    def search(
        project_id: UUID,
        body: RetrievalRequest,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> RetrievalResponse:
        if body.configuration is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=422, detail="configuration is required")
        result = retrieval.search(
            principal,
            project_id,
            body.query,
            body.configuration,
            body.top_k,
            request_id_provider(request),
            body.resolved_filters(),
            approximate=body.search_mode == "hnsw",
        )
        return RetrievalResponse.model_validate(result)

    @router.post("/projects/{project_id}/retrieval/lexical", response_model=RetrievalResponse)
    def lexical(
        project_id: UUID,
        body: RetrievalRequest,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> RetrievalResponse:
        result = retrieval.lexical(
            principal,
            project_id,
            body.query,
            body.top_k,
            request_id_provider(request),
            body.allowed_document_version_ids,
            filters=body.filters,
        )
        return RetrievalResponse.model_validate(result)

    @router.post("/projects/{project_id}/retrieval/dense", response_model=RetrievalResponse)
    def dense(
        project_id: UUID,
        body: RetrievalRequest,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> RetrievalResponse:
        result = retrieval.dense(
            principal,
            project_id,
            body.query,
            body.top_k,
            request_id_provider(request),
            body.allowed_document_version_ids,
            filters=body.filters,
            approximate=body.search_mode == "hnsw",
        )
        return RetrievalResponse.model_validate(result)

    @router.get(
        "/document-versions/{version_id}/indexing-status", response_model=IndexingStatusResponse
    )
    def status(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> IndexingStatusResponse:
        return IndexingStatusResponse.model_validate(
            indexing.status(principal, version_id, request_id_provider(request))
        )

    @router.post("/document-versions/{version_id}/index", response_model=IndexingStatusResponse)
    def index(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> IndexingStatusResponse:
        return IndexingStatusResponse.model_validate(
            indexing.request(principal, version_id, request_id_provider(request))
        )

    return router
