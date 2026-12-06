from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.config import Settings
from evidenceos.domain.enums import (
    AuditOutcome,
    DocumentRole,
    IngestionErrorCategory,
    ProcessingStatus,
    ProjectRole,
    SecurityAction,
)
from evidenceos.observability import traceparent
from evidenceos.persistence.intake_repositories import IntakeRepository
from evidenceos.persistence.models import (
    Document,
    DocumentVersion,
    IngestionJob,
    IngestionOutbox,
    Project,
    UploadRequest,
)
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import unit_of_work
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import PermissionDenied, ResourceNotFound
from evidenceos.security.policy import Permission, is_allowed
from evidenceos.security.services import AuditService

from .storage import ObjectMetadata, ObjectStorage, ObjectStorageError
from .validation import ValidatedUpload

IDEMPOTENCY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{8,200}$")


class IdempotencyConflict(RuntimeError):
    pass


class InvalidIntakeState(RuntimeError):
    pass


@dataclass(frozen=True)
class IntakeResult:
    document: Document
    version: DocumentVersion
    job: IngestionJob
    replayed: bool


class IntakeService:
    def __init__(
        self, settings: Settings, factory: sessionmaker[Session], storage: ObjectStorage
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.storage = storage
        self.audit = AuditService(factory)

    def authorize_project_edit(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        request_id: str,
    ) -> None:
        """Authorize an upload before the request body is parsed."""
        with self.factory() as session:
            self._authorize(
                IntakeRepository(session),
                principal,
                project_id,
                Permission.EDIT_PROJECT_CONTENT,
                request_id=request_id,
            )

    def authorize_document_edit(
        self,
        principal: AuthenticatedPrincipal,
        document_id: UUID,
        *,
        request_id: str,
    ) -> None:
        """Authorize a version upload before the request body is parsed."""
        with self.factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                self._record_not_found_denial(principal, document_id, request_id)
            assert document is not None
            self._authorize(
                IntakeRepository(session),
                principal,
                document.project_id,
                Permission.EDIT_PROJECT_CONTENT,
                request_id=request_id,
            )

    def create_document(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        title: str,
        role: DocumentRole,
        upload: ValidatedUpload,
        idempotency_key: str,
        request_id: str,
    ) -> IntakeResult:
        document_id = uuid4()
        return self._upload(
            principal,
            project_id,
            document_id=document_id,
            title=title,
            role=role,
            upload=upload,
            idempotency_key=idempotency_key,
            operation="create_document",
            request_id=request_id,
            create_document=True,
        )

    def create_version(
        self,
        principal: AuthenticatedPrincipal,
        document_id: UUID,
        *,
        upload: ValidatedUpload,
        idempotency_key: str,
        request_id: str,
    ) -> IntakeResult:
        with self.factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                if request_id is not None:
                    self._record_not_found_denial(principal, document_id, request_id)
                raise ResourceNotFound
            title, role, project_id = document.title, document.role, document.project_id
        return self._upload(
            principal,
            project_id,
            document_id=document_id,
            title=title,
            role=role,
            upload=upload,
            idempotency_key=idempotency_key,
            operation="create_version",
            request_id=request_id,
            create_document=False,
        )

    def _upload(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        document_id: UUID,
        title: str,
        role: DocumentRole,
        upload: ValidatedUpload,
        idempotency_key: str,
        operation: str,
        request_id: str,
        create_document: bool,
    ) -> IntakeResult:
        if not IDEMPOTENCY_PATTERN.fullmatch(idempotency_key):
            raise IdempotencyConflict("invalid idempotency key")
        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "operation": operation,
                    "document_id": None if create_document else str(document_id),
                    "title": title,
                    "role": role.value,
                    "filename": upload.display_filename,
                    "media_type": upload.media_type,
                    "checksum": upload.checksum_sha256,
                    "size": upload.byte_size,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        upload_id = str(uuid4())
        object_key: str | None = None
        object_created = False
        try:
            with unit_of_work(self.factory) as session:
                repository = IntakeRepository(session)
                project, project_role = self._authorize(
                    repository,
                    principal,
                    project_id,
                    Permission.EDIT_PROJECT_CONTENT,
                    request_id=request_id,
                )
                del project_role
                scope = (
                    f"{principal.user_id}:{project.organization_id}:{project.id}:"
                    f"{operation}:{idempotency_key}"
                )
                repository.advisory_lock(scope)
                existing_request = repository.upload_request(
                    principal.user_id,
                    project.organization_id,
                    project.id,
                    operation,
                    idempotency_key,
                )
                if existing_request is not None:
                    if existing_request.request_fingerprint != fingerprint:
                        raise IdempotencyConflict("idempotency key conflicts with prior request")
                    document, version, job = repository.result(existing_request)
                    return IntakeResult(document, version, job, True)

                if create_document:
                    document = Document(
                        id=document_id,
                        organization_id=project.organization_id,
                        project_id=project.id,
                        title=title.strip(),
                        role=role,
                    )
                    session.add(document)
                    session.flush()
                else:
                    locked_document = repository.lock_document(
                        document_id, project.organization_id, project.id
                    )
                    if locked_document is None:
                        raise ResourceNotFound
                    document = locked_document

                duplicate = repository.version_by_checksum(document.id, upload.checksum_sha256)
                if duplicate is not None:
                    duplicate_job = repository.job_for_version(duplicate.id)
                    assert duplicate_job is not None
                    request_record = UploadRequest(
                        actor_user_id=principal.user_id,
                        organization_id=project.organization_id,
                        project_id=project.id,
                        operation=operation,
                        idempotency_key=idempotency_key,
                        request_fingerprint=fingerprint,
                        document_id=document.id,
                        document_version_id=duplicate.id,
                        ingestion_job_id=duplicate_job.id,
                    )
                    repository.add_all(request_record)
                    return IntakeResult(document, duplicate, duplicate_job, True)

                version_id, job_id = uuid4(), uuid4()
                version_number = repository.next_version_number(document.id)
                object_key = (
                    f"tenants/{project.organization_id}/projects/{project.id}/documents/"
                    f"{document.id}/versions/{version_id}/original"
                )
                version = DocumentVersion(
                    id=version_id,
                    organization_id=project.organization_id,
                    project_id=project.id,
                    document_id=document.id,
                    version_number=version_number,
                    filename=upload.display_filename,
                    media_type=upload.media_type,
                    storage_key=object_key,
                    checksum_sha256=upload.checksum_sha256,
                    byte_size=upload.byte_size,
                    processing_status=ProcessingStatus.QUEUED,
                )
                job = IngestionJob(
                    id=job_id,
                    organization_id=project.organization_id,
                    project_id=project.id,
                    document_version_id=version_id,
                    status=ProcessingStatus.QUEUED,
                    max_attempts=self.settings.ingestion_max_attempts,
                )
                outbox = IngestionOutbox(
                    organization_id=project.organization_id,
                    project_id=project.id,
                    ingestion_job_id=job_id,
                    traceparent=traceparent(),
                )
                request_record = UploadRequest(
                    actor_user_id=principal.user_id,
                    organization_id=project.organization_id,
                    project_id=project.id,
                    operation=operation,
                    idempotency_key=idempotency_key,
                    request_fingerprint=fingerprint,
                    document_id=document.id,
                    document_version_id=version_id,
                    ingestion_job_id=job_id,
                )
                repository.add_all(version, job, outbox, request_record)
                self.storage.ensure_bucket()
                metadata = ObjectMetadata(upload.byte_size, upload.checksum_sha256, upload_id)
                self.storage.put_immutable(
                    object_key, upload.file, metadata=metadata, media_type=upload.media_type
                )
                object_created = True
                if self.storage.inspect(object_key) != metadata:
                    raise ObjectStorageError("object integrity verification failed")
                SecurityRepository(session).append_audit(
                    actor_user_id=principal.user_id,
                    organization_id=project.organization_id,
                    project_id=project.id,
                    action=(
                        SecurityAction.UPLOAD_DOCUMENT
                        if create_document
                        else SecurityAction.UPLOAD_DOCUMENT_VERSION
                    ),
                    outcome=AuditOutcome.SUCCESS,
                    reason_code="immutable_original_accepted",
                    request_id=request_id,
                    resource_type="document_version",
                    resource_id=version.id,
                    metadata={"document_role": role.value, "media_type": upload.media_type},
                )
                return IntakeResult(document, version, job, False)
        except BaseException:
            if object_created and object_key is not None:
                self.storage.delete_if_owned(object_key, upload_id)
            raise

    def list_documents(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        request_id: str | None = None,
    ) -> list[Document]:
        with self.factory() as session:
            repository = IntakeRepository(session)
            self._authorize(
                repository,
                principal,
                project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            return repository.list_documents(project_id, principal.user_id)

    def get_document(
        self,
        principal: AuthenticatedPrincipal,
        document_id: UUID,
        *,
        request_id: str | None = None,
    ) -> Document:
        with self.factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise ResourceNotFound
            repository = IntakeRepository(session)
            self._authorize(
                repository,
                principal,
                document.project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            return document

    def list_versions(
        self,
        principal: AuthenticatedPrincipal,
        document_id: UUID,
        *,
        request_id: str | None = None,
    ) -> list[DocumentVersion]:
        document = self.get_document(principal, document_id, request_id=request_id)
        with self.factory() as session:
            return IntakeRepository(session).versions(document.id)

    def get_version(
        self,
        principal: AuthenticatedPrincipal,
        version_id: UUID,
        *,
        request_id: str | None = None,
    ) -> DocumentVersion:
        with self.factory() as session:
            version = session.get(DocumentVersion, version_id)
            if version is None:
                if request_id is not None:
                    self._record_not_found_denial(principal, version_id, request_id)
                raise ResourceNotFound
            self._authorize(
                IntakeRepository(session),
                principal,
                version.project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            return version

    def get_job(
        self,
        principal: AuthenticatedPrincipal,
        job_id: UUID,
        *,
        request_id: str | None = None,
    ) -> IngestionJob:
        with self.factory() as session:
            job = session.get(IngestionJob, job_id)
            if job is None:
                if request_id is not None:
                    self._record_not_found_denial(principal, job_id, request_id)
                raise ResourceNotFound
            self._authorize(
                IntakeRepository(session),
                principal,
                job.project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            return job

    def get_version_job(
        self,
        principal: AuthenticatedPrincipal,
        version_id: UUID,
        *,
        request_id: str | None = None,
    ) -> IngestionJob:
        with self.factory() as session:
            version = session.get(DocumentVersion, version_id)
            if version is None:
                raise ResourceNotFound
            self._authorize(
                IntakeRepository(session),
                principal,
                version.project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            job = session.scalar(
                select(IngestionJob)
                .where(IngestionJob.document_version_id == version_id)
                .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
                .limit(1)
            )
            if job is None:
                raise ResourceNotFound
            return job

    def retry_job(
        self, principal: AuthenticatedPrincipal, job_id: UUID, *, request_id: str
    ) -> IngestionJob:
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            if job is None:
                raise ResourceNotFound
            self._authorize(
                IntakeRepository(session),
                principal,
                job.project_id,
                Permission.EDIT_PROJECT_CONTENT,
                request_id=request_id,
            )
            if job.status not in {
                ProcessingStatus.FAILED,
                ProcessingStatus.NEEDS_REVIEW,
                ProcessingStatus.READY,
            }:
                raise InvalidIntakeState("job is not retryable")
            reprocessing = job.status == ProcessingStatus.READY
            job.status = ProcessingStatus.QUEUED
            if reprocessing:
                job.attempt_count = 0
            job.error_category = None
            job.error_code = None
            job.error_message = None
            job.started_at = None
            job.completed_at = None
            job.retry_available_at = None
            version = session.get(DocumentVersion, job.document_version_id)
            assert version is not None
            version.processing_status = ProcessingStatus.QUEUED
            outbox = session.scalar(
                select(IngestionOutbox).where(IngestionOutbox.ingestion_job_id == job.id)
            )
            assert outbox is not None
            outbox.dispatched_at = None
            outbox.terminal_at = None
            outbox.available_at = datetime.now(UTC)
            outbox.dispatch_attempts = 0
            outbox.last_error_code = None
            job.celery_task_id = None
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=job.organization_id,
                project_id=job.project_id,
                action=(
                    SecurityAction.REPROCESS_EXTRACTION
                    if reprocessing
                    else SecurityAction.RETRY_INGESTION
                ),
                outcome=AuditOutcome.SUCCESS,
                reason_code="reprocess_queued" if reprocessing else "retry_queued",
                request_id=request_id,
                resource_type="ingestion_job",
                resource_id=job.id,
            )
            return job

    def cancel_job(
        self, principal: AuthenticatedPrincipal, job_id: UUID, *, request_id: str
    ) -> IngestionJob:
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            if job is None:
                raise ResourceNotFound
            self._authorize(
                IntakeRepository(session),
                principal,
                job.project_id,
                Permission.EDIT_PROJECT_CONTENT,
                request_id=request_id,
            )
            if job.status == ProcessingStatus.CANCELLED:
                return job
            if job.status not in {ProcessingStatus.QUEUED, ProcessingStatus.RUNNING}:
                raise InvalidIntakeState("job cannot be cancelled")
            now = datetime.now(UTC)
            job.status = ProcessingStatus.CANCELLED
            job.cancelled_at = now
            job.completed_at = now
            job.error_category = IngestionErrorCategory.CANCELLED
            job.error_code = "USER_CANCELLED"
            version = session.get(DocumentVersion, job.document_version_id)
            assert version is not None
            version.processing_status = ProcessingStatus.CANCELLED
            outbox = session.scalar(
                select(IngestionOutbox).where(IngestionOutbox.ingestion_job_id == job.id)
            )
            assert outbox is not None
            if outbox.dispatched_at is None:
                outbox.terminal_at = now
                outbox.last_error_code = "USER_CANCELLED"
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=job.organization_id,
                project_id=job.project_id,
                action=SecurityAction.CANCEL_INGESTION,
                outcome=AuditOutcome.SUCCESS,
                reason_code="cancelled",
                request_id=request_id,
                resource_type="ingestion_job",
                resource_id=job.id,
            )
            return job

    def _authorize(
        self,
        repository: IntakeRepository,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        permission: Permission,
        *,
        request_id: str | None = None,
    ) -> tuple[Project, ProjectRole | None]:
        context = repository.project_context(project_id, principal.user_id)
        if context is None:
            if request_id is not None:
                self._record_not_found_denial(principal, project_id, request_id)
            raise ResourceNotFound
        project, organization_role, project_role = context
        if not is_allowed(
            permission,
            organization_role=organization_role,
            project_role=project_role,
        ):
            if request_id is not None:
                self.audit.record(
                    actor_user_id=principal.user_id,
                    organization_id=project.organization_id,
                    project_id=project.id,
                    action=SecurityAction.AUTHORIZATION_DENIED,
                    outcome=AuditOutcome.DENIED,
                    reason_code="permission_denied",
                    request_id=request_id,
                    resource_type="project",
                    resource_id=project.id,
                )
            raise PermissionDenied
        return project, project_role

    def _record_not_found_denial(
        self,
        principal: AuthenticatedPrincipal,
        resource_id: UUID,
        request_id: str,
    ) -> None:
        self.audit.record(
            actor_user_id=principal.user_id,
            organization_id=None,
            project_id=None,
            action=SecurityAction.AUTHORIZATION_DENIED,
            outcome=AuditOutcome.DENIED,
            reason_code="resource_not_found_or_cross_tenant",
            request_id=request_id,
            resource_type="project",
            resource_id=resource_id,
        )
        raise ResourceNotFound


class PlaceholderProcessor:
    def __init__(self, factory: sessionmaker[Session], storage: ObjectStorage) -> None:
        self.factory = factory
        self.storage = storage

    def process(self, job_id: UUID) -> str:
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            if job is None or job.status == ProcessingStatus.CANCELLED:
                return "ignored"
            if job.status == ProcessingStatus.RUNNING:
                pass
            elif job.status != ProcessingStatus.QUEUED:
                return "duplicate"
            elif job.attempt_count >= job.max_attempts:
                self._fail(
                    session, job, IngestionErrorCategory.PERMANENT_PROCESSING, "RETRY_EXHAUSTED"
                )
                return "failed"
            else:
                job.status = ProcessingStatus.RUNNING
                job.attempt_count += 1
                job.started_at = datetime.now(UTC)
                version = session.get(DocumentVersion, job.document_version_id)
                assert version is not None
                version.processing_status = ProcessingStatus.RUNNING

        with self.factory() as session:
            job = session.get(IngestionJob, job_id)
            assert job is not None
            version = session.get(DocumentVersion, job.document_version_id)
            assert version is not None
            expected = ObjectMetadata(version.byte_size, version.checksum_sha256, "")
            actual = self.storage.inspect(version.storage_key)
            if (
                actual.byte_size != expected.byte_size
                or actual.checksum_sha256 != expected.checksum_sha256
            ):
                with unit_of_work(self.factory) as failure_session:
                    locked = failure_session.scalar(
                        select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
                    )
                    assert locked is not None
                    self._fail(
                        failure_session,
                        locked,
                        IngestionErrorCategory.STORAGE,
                        "OBJECT_INTEGRITY_MISMATCH",
                    )
                return "failed"

        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            assert job is not None
            if job.status != ProcessingStatus.RUNNING:
                return "cancelled"
            now = datetime.now(UTC)
            job.status = ProcessingStatus.NEEDS_REVIEW
            job.error_category = IngestionErrorCategory.PARSER_NOT_IMPLEMENTED
            job.error_code = "PARSER_NOT_IMPLEMENTED"
            job.error_message = "Parsing is intentionally deferred"
            job.completed_at = now
            version = session.get(DocumentVersion, job.document_version_id)
            assert version is not None
            version.processing_status = ProcessingStatus.NEEDS_REVIEW
            return "needs_review"

    def fail_dependency(self, job_id: UUID, category: IngestionErrorCategory, code: str) -> None:
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            if job is not None and job.status in {
                ProcessingStatus.QUEUED,
                ProcessingStatus.RUNNING,
            }:
                self._fail(session, job, category, code)

    @staticmethod
    def _fail(
        session: Session,
        job: IngestionJob,
        category: IngestionErrorCategory,
        code: str,
    ) -> None:
        now = datetime.now(UTC)
        job.status = ProcessingStatus.FAILED
        job.error_category = category
        job.error_code = code
        job.error_message = "Ingestion could not be completed"
        job.completed_at = now
        version = session.get(DocumentVersion, job.document_version_id)
        assert version is not None
        version.processing_status = ProcessingStatus.FAILED
        SecurityRepository(session).append_audit(
            organization_id=job.organization_id,
            project_id=job.project_id,
            action=SecurityAction.INGESTION_TERMINAL_FAILURE,
            outcome=AuditOutcome.FAILURE,
            reason_code=code.casefold()[:100],
            request_id=f"worker:{job.id}",
            resource_type="ingestion_job",
            resource_id=job.id,
            metadata={"error_code": code},
        )
