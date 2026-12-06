from __future__ import annotations

# FastAPI intentionally declares dependency providers as default values.
# ruff: noqa: B008
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from starlette.datastructures import UploadFile

from evidenceos.domain.enums import DocumentRole
from evidenceos.intake.schemas import (
    DocumentResponse,
    DocumentVersionResponse,
    IngestionJobResponse,
    IntakeResponse,
)
from evidenceos.intake.services import IntakeResult, IntakeService
from evidenceos.intake.validation import stream_and_validate
from evidenceos.security.context import AuthenticatedPrincipal


@dataclass(frozen=True)
class IntakeServices:
    intake: IntakeService


def _response(result: IntakeResult) -> IntakeResponse:
    return IntakeResponse(
        document=DocumentResponse.model_validate(result.document),
        version=DocumentVersionResponse.model_validate(result.version),
        ingestion_job=IngestionJobResponse.model_validate(result.job),
        replayed=result.replayed,
    )


def build_intake_router(
    services: IntakeServices,
    principal_dependency: Callable[..., AuthenticatedPrincipal],
    request_id_provider: Callable[[Request], str],
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/projects/{project_id}/documents",
        response_model=IntakeResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["documents"],
    )
    async def create_document(
        project_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
        idempotency_key: str = Header(alias="Idempotency-Key"),
    ) -> IntakeResponse:
        request_id = request_id_provider(request)
        services.intake.authorize_project_edit(principal, project_id, request_id=request_id)
        form = await request.form(
            max_files=1,
            max_fields=3,
            max_part_size=services.intake.settings.upload_max_bytes,
        )
        file = form.get("file")
        title_value = form.get("title")
        role_value = form.get("role")
        if not isinstance(file, UploadFile) or not isinstance(title_value, str):
            raise HTTPException(status_code=422, detail="invalid multipart upload")
        title = title_value.strip()
        if not title or len(title) > 500 or not isinstance(role_value, str):
            raise HTTPException(status_code=422, detail="invalid document metadata")
        try:
            role = DocumentRole(role_value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid document metadata") from exc
        upload = stream_and_validate(
            file.file, file.filename, file.content_type, services.intake.settings
        )
        try:
            return _response(
                services.intake.create_document(
                    principal,
                    project_id,
                    title=title,
                    role=role,
                    upload=upload,
                    idempotency_key=idempotency_key,
                    request_id=request_id,
                )
            )
        finally:
            upload.close()

    @router.post(
        "/documents/{document_id}/versions",
        response_model=IntakeResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["documents"],
    )
    async def create_version(
        document_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
        idempotency_key: str = Header(alias="Idempotency-Key"),
    ) -> IntakeResponse:
        request_id = request_id_provider(request)
        services.intake.authorize_document_edit(principal, document_id, request_id=request_id)
        form = await request.form(
            max_files=1,
            max_fields=1,
            max_part_size=services.intake.settings.upload_max_bytes,
        )
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise HTTPException(status_code=422, detail="invalid multipart upload")
        upload = stream_and_validate(
            file.file, file.filename, file.content_type, services.intake.settings
        )
        try:
            return _response(
                services.intake.create_version(
                    principal,
                    document_id,
                    upload=upload,
                    idempotency_key=idempotency_key,
                    request_id=request_id,
                )
            )
        finally:
            upload.close()

    @router.get(
        "/projects/{project_id}/documents",
        response_model=list[DocumentResponse],
        tags=["documents"],
    )
    def list_documents(
        project_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[DocumentResponse]:
        return [
            DocumentResponse.model_validate(item)
            for item in services.intake.list_documents(
                principal, project_id, request_id=request_id_provider(request)
            )
        ]

    @router.get("/documents/{document_id}", response_model=DocumentResponse, tags=["documents"])
    def get_document(
        document_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> DocumentResponse:
        return DocumentResponse.model_validate(
            services.intake.get_document(
                principal, document_id, request_id=request_id_provider(request)
            )
        )

    @router.get(
        "/documents/{document_id}/versions",
        response_model=list[DocumentVersionResponse],
        tags=["documents"],
    )
    def list_versions(
        document_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[DocumentVersionResponse]:
        return [
            DocumentVersionResponse.model_validate(item)
            for item in services.intake.list_versions(
                principal, document_id, request_id=request_id_provider(request)
            )
        ]

    @router.get(
        "/document-versions/{version_id}",
        response_model=DocumentVersionResponse,
        tags=["documents"],
    )
    def get_version(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> DocumentVersionResponse:
        return DocumentVersionResponse.model_validate(
            services.intake.get_version(
                principal, version_id, request_id=request_id_provider(request)
            )
        )

    @router.get(
        "/document-versions/{version_id}/ingestion-job",
        response_model=IngestionJobResponse,
        tags=["ingestion"],
    )
    def version_job(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> IngestionJobResponse:
        return IngestionJobResponse.model_validate(
            services.intake.get_version_job(
                principal, version_id, request_id=request_id_provider(request)
            )
        )

    @router.get("/document-versions/{version_id}/original", tags=["documents"])
    def original(
        version_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> Response:
        version = services.intake.get_version(
            principal, version_id, request_id=request_id_provider(request)
        )
        content = services.intake.storage.read_bytes(
            version.storage_key, services.intake.settings.upload_max_bytes
        )
        media_type = (
            "application/pdf"
            if version.media_type == "application/pdf"
            else ("application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        )
        return Response(
            content=content,
            media_type=media_type,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "inline"
                if media_type == "application/pdf"
                else "attachment",
            },
        )

    @router.get(
        "/ingestion-jobs/{job_id}",
        response_model=IngestionJobResponse,
        tags=["ingestion"],
    )
    def get_job(
        job_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> IngestionJobResponse:
        return IngestionJobResponse.model_validate(
            services.intake.get_job(principal, job_id, request_id=request_id_provider(request))
        )

    @router.post(
        "/ingestion-jobs/{job_id}/retry",
        response_model=IngestionJobResponse,
        tags=["ingestion"],
    )
    def retry_job(
        job_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> IngestionJobResponse:
        return IngestionJobResponse.model_validate(
            services.intake.retry_job(principal, job_id, request_id=request_id_provider(request))
        )

    @router.post(
        "/ingestion-jobs/{job_id}/cancel",
        response_model=IngestionJobResponse,
        tags=["ingestion"],
    )
    def cancel_job(
        job_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> IngestionJobResponse:
        return IngestionJobResponse.model_validate(
            services.intake.cancel_job(principal, job_id, request_id=request_id_provider(request))
        )

    return router
