"""P09 requirement extraction, review, and export routes."""

from __future__ import annotations

# FastAPI dependency defaults are intentional.
# ruff: noqa: B008
from collections.abc import Callable, Sequence
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from evidenceos.requirements.service import (
    RequirementService,
    RequirementSubmission,
    RequirementView,
    ReviewConflict,
    ReviewEventView,
    ReviewSubmission,
)
from evidenceos.security.context import AuthenticatedPrincipal


def build_requirements_router(
    service: RequirementService,
    principal_dependency: Callable[..., AuthenticatedPrincipal],
) -> APIRouter:
    router = APIRouter(tags=["requirements"])

    @router.put("/projects/{project_id}/requirement-aliases")
    def set_aliases(
        project_id: UUID,
        aliases: dict[str, str],
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> dict[str, str]:
        del request
        try:
            return service.set_aliases(principal, project_id, aliases)
        except ReviewConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/projects/{project_id}/document-versions/{version_id}/requirements/extract")
    def extract(
        project_id: UUID,
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[RequirementView]:
        del request
        try:
            return service.extract(principal, project_id, version_id)
        except ReviewConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/projects/{project_id}/requirements", status_code=201)
    def create(
        project_id: UUID,
        body: RequirementSubmission,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> RequirementView:
        del request
        try:
            return service.create(principal, project_id, body)
        except ReviewConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/projects/{project_id}/requirements")
    def list_requirements(
        project_id: UUID,
        request: Request,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[RequirementView]:
        del request
        return service.list(principal, project_id, offset=offset, limit=limit)

    @router.get("/projects/{project_id}/requirements/export")
    def export(
        project_id: UUID,
        request: Request,
        format: str = Query(pattern="^(json|csv)$"),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> Response:
        del request
        try:
            content = service.export(principal, project_id, format=format)
        except ReviewConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(
            content=content,
            media_type="application/json" if format == "json" else "text/csv; charset=utf-8",
        )

    @router.get("/projects/{project_id}/requirements/reconciliation")
    def reconciliation(
        project_id: UUID,
        request: Request,
        canonical_name: str = Query(min_length=1, max_length=500),
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> dict[str, object]:
        del request
        try:
            return service.reconciliation(principal, project_id, canonical_name)
        except ReviewConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/requirements/{requirement_id}")
    def get_requirement(
        requirement_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> RequirementView:
        del request
        return service.get(principal, requirement_id)

    @router.post("/requirements/{requirement_id}/reviews")
    def review(
        requirement_id: UUID,
        body: ReviewSubmission,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> RequirementView:
        del request
        try:
            return service.review(principal, requirement_id, body)
        except ReviewConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/requirements/{requirement_id}/reviews")
    def review_history(
        requirement_id: UUID,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> Sequence[ReviewEventView]:
        return service.history(principal, requirement_id)

    return router
