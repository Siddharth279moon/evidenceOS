"""Authorized P11 deletion and redacted cleanup status endpoints."""

from __future__ import annotations

# FastAPI intentionally declares dependency providers as default values.
# ruff: noqa: B008
from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict

from evidenceos.persistence.models import DeletionTask
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.deletion import DeletionService


class DeletionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: UUID
    target_kind: str
    target_id: UUID
    status: str
    attempts: int
    last_error_code: str | None


def _response(task: DeletionTask) -> DeletionResponse:
    return DeletionResponse(
        task_id=task.id,
        target_kind=task.target_kind,
        target_id=task.target_id,
        status=task.status,
        attempts=task.attempts,
        last_error_code=task.last_error_code,
    )


def build_deletion_router(
    service: DeletionService,
    principal_dependency: Callable[..., AuthenticatedPrincipal],
    request_id_provider: Callable[[Request], str],
) -> APIRouter:
    router = APIRouter(tags=["deletion"])

    @router.delete(
        "/document-versions/{version_id}",
        response_model=DeletionResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def delete_version(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> DeletionResponse:
        return _response(
            service.delete_version(principal, version_id, request_id=request_id_provider(request))
        )

    @router.delete(
        "/projects/{project_id}",
        response_model=DeletionResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def delete_project(
        project_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> DeletionResponse:
        return _response(
            service.delete_project(principal, project_id, request_id=request_id_provider(request))
        )

    @router.get("/deletion-tasks/{task_id}", response_model=DeletionResponse)
    def deletion_status(
        task_id: UUID,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> DeletionResponse:
        return _response(service.status(principal, task_id))

    @router.post("/deletion-tasks/{task_id}/retry", response_model=DeletionResponse)
    def retry_cleanup(
        task_id: UUID,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> DeletionResponse:
        return _response(service.retry_failed(principal, task_id))

    return router
