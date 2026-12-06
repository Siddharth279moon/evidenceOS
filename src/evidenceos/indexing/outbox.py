from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from celery import Celery
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.domain.enums import AuditOutcome, IndexingStatus, SecurityAction
from evidenceos.persistence.models import IndexingOutbox, IndexingRun
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import unit_of_work


class IndexingPublisher(Protocol):
    def publish(self, run_id: UUID) -> str: ...


class CeleryIndexingPublisher:
    def __init__(self, app: Celery) -> None:
        self.app = app

    def publish(self, run_id: UUID, traceparent: str | None = None) -> str:
        return str(
            self.app.send_task(
                "evidenceos.process_indexing",
                args=[str(run_id)],
                headers={"traceparent": traceparent} if traceparent else {},
            ).id
        )


class IndexingOutboxRelay:
    def __init__(
        self, factory: sessionmaker[Session], publisher: IndexingPublisher, *, max_attempts: int = 8
    ) -> None:
        self.factory = factory
        self.publisher = publisher
        self.max_attempts = max_attempts

    def dispatch(self, limit: int = 50) -> int:
        dispatched = 0
        with unit_of_work(self.factory) as session:
            rows = list(
                session.scalars(
                    select(IndexingOutbox)
                    .where(
                        IndexingOutbox.dispatched_at.is_(None),
                        IndexingOutbox.terminal_at.is_(None),
                        IndexingOutbox.available_at <= datetime.now(UTC),
                    )
                    .order_by(IndexingOutbox.created_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            for row in rows:
                try:
                    if isinstance(self.publisher, CeleryIndexingPublisher):
                        self.publisher.publish(row.indexing_run_id, row.traceparent)
                    else:
                        self.publisher.publish(row.indexing_run_id)
                    row.dispatched_at = datetime.now(UTC)
                    row.last_error_code = None
                    dispatched += 1
                except Exception:
                    row.dispatch_attempts += 1
                    row.last_error_code = "DISPATCH_FAILED"
                    if row.dispatch_attempts >= self.max_attempts:
                        now = datetime.now(UTC)
                        row.terminal_at = now
                        run = session.get(IndexingRun, row.indexing_run_id)
                        if run is not None and run.status == IndexingStatus.QUEUED:
                            run.status = IndexingStatus.FAILED
                            run.active = False
                            run.completed_at = now
                            run.error_category = "dispatch"
                            run.error_code = "BROKER_PUBLICATION_EXHAUSTED"
                            SecurityRepository(session).append_audit(
                                organization_id=run.organization_id,
                                project_id=run.project_id,
                                action=SecurityAction.INDEXING_FAILED,
                                outcome=AuditOutcome.FAILURE,
                                reason_code="broker_publication_exhausted",
                                request_id=f"outbox:{row.id}",
                                resource_type="indexing_run",
                                resource_id=run.id,
                                metadata={"error_code": run.error_code},
                            )
                    else:
                        delay = min(2**row.dispatch_attempts, 60)
                        row.available_at = datetime.now(UTC) + timedelta(seconds=delay)
        return dispatched
