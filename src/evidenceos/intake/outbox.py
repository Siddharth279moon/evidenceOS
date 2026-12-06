from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from celery import Celery
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.domain.enums import (
    AuditOutcome,
    IngestionErrorCategory,
    ProcessingStatus,
    SecurityAction,
)
from evidenceos.persistence.intake_repositories import IntakeRepository
from evidenceos.persistence.models import DocumentVersion, IngestionJob
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import unit_of_work


class TaskPublisher(Protocol):
    def publish(self, job_id: UUID) -> str: ...


class CeleryTaskPublisher:
    def __init__(self, celery_app: Celery) -> None:
        self.celery_app = celery_app

    def publish(self, job_id: UUID, traceparent: str | None = None) -> str:
        result = self.celery_app.send_task(
            "evidenceos.process_ingestion",
            args=[str(job_id)],
            headers={"traceparent": traceparent} if traceparent else {},
        )
        return str(result.id)


class OutboxRelay:
    def __init__(
        self,
        factory: sessionmaker[Session],
        publisher: TaskPublisher,
        *,
        max_attempts: int = 8,
    ) -> None:
        self.factory = factory
        self.publisher = publisher
        self.max_attempts = max_attempts

    def dispatch(self, *, limit: int = 20) -> int:
        dispatched = 0
        with unit_of_work(self.factory) as session:
            rows = IntakeRepository(session).pending_outbox(limit)
            for row in rows:
                try:
                    task_id = (
                        self.publisher.publish(row.ingestion_job_id, row.traceparent)
                        if isinstance(self.publisher, CeleryTaskPublisher)
                        else self.publisher.publish(row.ingestion_job_id)
                    )
                except Exception:
                    row.dispatch_attempts += 1
                    row.last_error_code = "BROKER_PUBLICATION_FAILED"
                    if row.dispatch_attempts >= self.max_attempts:
                        now = datetime.now(UTC)
                        row.terminal_at = now
                        job = session.get(IngestionJob, row.ingestion_job_id)
                        assert job is not None
                        if job.status == ProcessingStatus.QUEUED:
                            job.status = ProcessingStatus.FAILED
                            job.started_at = now
                            job.completed_at = now
                            job.error_category = IngestionErrorCategory.DISPATCH
                            job.error_code = "BROKER_PUBLICATION_EXHAUSTED"
                            job.error_message = "Ingestion could not be dispatched"
                            version = session.get(DocumentVersion, job.document_version_id)
                            assert version is not None
                            version.processing_status = ProcessingStatus.FAILED
                            SecurityRepository(session).append_audit(
                                organization_id=job.organization_id,
                                project_id=job.project_id,
                                action=SecurityAction.INGESTION_TERMINAL_FAILURE,
                                outcome=AuditOutcome.FAILURE,
                                reason_code="broker_publication_exhausted",
                                request_id=f"outbox:{row.id}",
                                resource_type="ingestion_job",
                                resource_id=job.id,
                                metadata={"error_code": job.error_code},
                            )
                    else:
                        base_delay = min(2**row.dispatch_attempts, 300)
                        jitter = row.id.int % max(1, min(base_delay // 4 + 1, 11))
                        delay = min(base_delay + jitter, 300)
                        row.available_at = datetime.now(UTC) + timedelta(seconds=delay)
                    continue
                row.dispatch_attempts += 1
                row.dispatched_at = datetime.now(UTC)
                row.last_error_code = None
                job = session.get(IngestionJob, row.ingestion_job_id)
                assert job is not None
                job.celery_task_id = task_id
                dispatched += 1
        return dispatched
