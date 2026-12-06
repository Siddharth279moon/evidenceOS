from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from evidenceos.domain.enums import OrganizationRole, ProjectRole
from evidenceos.persistence.models import (
    Document,
    DocumentVersion,
    IngestionJob,
    IngestionOutbox,
    OrganizationMembership,
    Project,
    ProjectMembership,
    UploadRequest,
)


class IntakeRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def project_context(
        self, project_id: UUID, user_id: UUID
    ) -> tuple[Project, OrganizationRole, ProjectRole | None] | None:
        row = self.session.execute(
            select(Project, OrganizationMembership.role, ProjectMembership.role)
            .join(
                OrganizationMembership,
                OrganizationMembership.organization_id == Project.organization_id,
            )
            .outerjoin(
                ProjectMembership,
                (ProjectMembership.project_id == Project.id)
                & (ProjectMembership.user_id == user_id),
            )
            .where(
                Project.id == project_id,
                OrganizationMembership.user_id == user_id,
                or_(
                    OrganizationMembership.role == OrganizationRole.OWNER,
                    ProjectMembership.id.is_not(None),
                ),
            )
        ).one_or_none()
        return None if row is None else (row[0], row[1], row[2])

    def advisory_lock(self, scope: str) -> None:
        self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"), {"scope": scope}
        )

    def lock_document(
        self, document_id: UUID, organization_id: UUID, project_id: UUID
    ) -> Document | None:
        return self.session.scalar(
            select(Document)
            .where(
                Document.id == document_id,
                Document.organization_id == organization_id,
                Document.project_id == project_id,
            )
            .with_for_update()
        )

    def upload_request(
        self,
        actor_user_id: UUID,
        organization_id: UUID,
        project_id: UUID,
        operation: str,
        key: str,
    ) -> UploadRequest | None:
        return self.session.scalar(
            select(UploadRequest).where(
                UploadRequest.actor_user_id == actor_user_id,
                UploadRequest.organization_id == organization_id,
                UploadRequest.project_id == project_id,
                UploadRequest.operation == operation,
                UploadRequest.idempotency_key == key,
            )
        )

    def version_by_checksum(self, document_id: UUID, checksum: str) -> DocumentVersion | None:
        return self.session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document_id,
                DocumentVersion.checksum_sha256 == checksum,
            )
        )

    def next_version_number(self, document_id: UUID) -> int:
        return (
            int(
                self.session.scalar(
                    select(func.coalesce(func.max(DocumentVersion.version_number), 0)).where(
                        DocumentVersion.document_id == document_id
                    )
                )
                or 0
            )
            + 1
        )

    def job_for_version(self, version_id: UUID) -> IngestionJob | None:
        return self.session.scalar(
            select(IngestionJob).where(IngestionJob.document_version_id == version_id)
        )

    def result(self, request: UploadRequest) -> tuple[Document, DocumentVersion, IngestionJob]:
        document = self.session.get(Document, request.document_id)
        version = self.session.get(DocumentVersion, request.document_version_id)
        job = self.session.get(IngestionJob, request.ingestion_job_id)
        assert document is not None and version is not None and job is not None
        return document, version, job

    def add_all(self, *entities: object) -> None:
        self.session.add_all(list(entities))
        self.session.flush()

    def list_documents(self, project_id: UUID, user_id: UUID) -> list[Document]:
        context = self.project_context(project_id, user_id)
        if context is None:
            return []
        return list(
            self.session.scalars(
                select(Document)
                .where(Document.project_id == project_id)
                .order_by(Document.created_at, Document.id)
            )
        )

    def versions(self, document_id: UUID) -> list[DocumentVersion]:
        return list(
            self.session.scalars(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document_id)
                .order_by(DocumentVersion.version_number)
            )
        )

    def pending_outbox(self, limit: int) -> list[IngestionOutbox]:
        return list(
            self.session.scalars(
                select(IngestionOutbox)
                .where(
                    IngestionOutbox.dispatched_at.is_(None),
                    IngestionOutbox.terminal_at.is_(None),
                    IngestionOutbox.available_at <= func.now(),
                )
                .order_by(IngestionOutbox.available_at, IngestionOutbox.id)
                .with_for_update(skip_locked=True)
                .limit(limit)
            )
        )
