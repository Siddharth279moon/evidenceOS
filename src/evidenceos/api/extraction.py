from __future__ import annotations

# FastAPI intentionally declares dependency providers as default values.
# ruff: noqa: B008
from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from evidenceos.extraction.queries import ExtractionQueryService
from evidenceos.extraction.schemas import (
    BlockResponse,
    ExtractionReportResponse,
    PageResponse,
    ReprocessResponse,
    TableDetailResponse,
    TableResponse,
)
from evidenceos.security.context import AuthenticatedPrincipal


def build_extraction_router(
    service: ExtractionQueryService,
    principal_dependency: Callable[..., AuthenticatedPrincipal],
    request_id_provider: Callable[[Request], str],
) -> APIRouter:
    router = APIRouter(prefix="/document-versions/{version_id}", tags=["extraction"])

    @router.get("/extraction-report", response_model=ExtractionReportResponse)
    def report(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ExtractionReportResponse:
        return ExtractionReportResponse.model_validate(
            service.report(principal, version_id, request_id_provider(request))
        )

    @router.get("/pages", response_model=list[PageResponse])
    def pages(
        version_id: UUID,
        request: Request,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[PageResponse]:
        return [
            PageResponse.model_validate(value)
            for value in service.pages(
                principal, version_id, request_id_provider(request), offset, limit
            )
        ]

    @router.get("/blocks", response_model=list[BlockResponse])
    def blocks(
        version_id: UUID,
        request: Request,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[BlockResponse]:
        return [
            BlockResponse.model_validate(value)
            for value in service.blocks(
                principal, version_id, request_id_provider(request), offset, limit
            )
        ]

    @router.get("/tables", response_model=list[TableResponse])
    def tables(
        version_id: UUID,
        request: Request,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[TableResponse]:
        return [
            TableResponse.model_validate(value)
            for value in service.tables(
                principal, version_id, request_id_provider(request), offset, limit
            )
        ]

    @router.get("/tables/{table_id}", response_model=TableDetailResponse)
    def table(
        version_id: UUID,
        table_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> TableDetailResponse:
        return service.table(principal, version_id, table_id, request_id_provider(request))

    @router.post("/reprocess", response_model=ReprocessResponse)
    def reprocess(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ReprocessResponse:
        return service.reprocess(principal, version_id, request_id_provider(request))

    return router
