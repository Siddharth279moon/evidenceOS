from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from evidenceos.domain.enums import DocumentRole, IngestionErrorCategory, ProcessingStatus


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    organization_id: UUID
    project_id: UUID
    title: str
    role: DocumentRole
    created_at: datetime


class DocumentVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_id: UUID
    version_number: int
    filename: str
    media_type: str
    checksum_sha256: str
    byte_size: int
    processing_status: ProcessingStatus
    created_at: datetime


class IngestionJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_version_id: UUID
    status: ProcessingStatus
    attempt_count: int
    max_attempts: int
    error_category: IngestionErrorCategory | None
    error_code: str | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


class IntakeResponse(BaseModel):
    document: DocumentResponse
    version: DocumentVersionResponse
    ingestion_job: IngestionJobResponse
    replayed: bool = False


class MutationResponse(BaseModel):
    status: str
