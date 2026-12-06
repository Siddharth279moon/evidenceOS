from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from prometheus_client import start_http_server
from sqlalchemy import func, select

from evidenceos.config import get_settings
from evidenceos.indexing.outbox import CeleryIndexingPublisher, IndexingOutboxRelay
from evidenceos.intake.outbox import CeleryTaskPublisher, OutboxRelay
from evidenceos.intake.services import IntakeService
from evidenceos.intake.storage import S3ObjectStorage
from evidenceos.observability import QUEUE_AGE, QUEUE_DEPTH, event, pool, setup_telemetry, span
from evidenceos.persistence.models import IndexingOutbox, IngestionOutbox
from evidenceos.persistence.session import create_database_engine, create_session_factory
from evidenceos.security.deletion import DeletionService
from evidenceos.worker import celery_app

LOGGER = logging.getLogger("evidenceos.outbox_dispatcher")


def run_forever(*, interval_seconds: float = 2.0) -> None:
    """Continuously relay durable outbox rows without logging provider exceptions."""
    settings = get_settings()
    engine = create_database_engine(settings.postgres_dsn.get_secret_value())
    factory = create_session_factory(engine)
    relay = OutboxRelay(factory, CeleryTaskPublisher(celery_app))
    indexing_relay = IndexingOutboxRelay(factory, CeleryIndexingPublisher(celery_app))
    storage = S3ObjectStorage(settings)
    deletion = DeletionService(
        settings, factory, storage, IntakeService(settings, factory, storage)
    )
    setup_telemetry(
        "evidenceos-dispatcher",
        str(settings.otlp_http_endpoint) if settings.otlp_http_endpoint else None,
    )
    start_http_server(9102, addr="0.0.0.0")
    try:
        while True:
            try:
                with span("evidenceos.dispatch"):
                    relay.dispatch()
                    indexing_relay.dispatch()
                    deletion.process_pending()
                    deletion.prune_completed()
                    with factory() as session:
                        for label, model in (
                            ("ingestion", IngestionOutbox),
                            ("indexing", IndexingOutbox),
                        ):
                            count, oldest = session.execute(
                                select(func.count(), func.min(model.created_at)).where(
                                    model.dispatched_at.is_(None), model.terminal_at.is_(None)
                                )
                            ).one()
                            QUEUE_DEPTH.labels(label).set(count)
                            QUEUE_AGE.labels(label).set(
                                max(0.0, (datetime.now(UTC) - oldest).total_seconds())
                                if oldest
                                else 0
                            )
                    pool(engine, "dispatcher")
            except Exception:
                event("dispatch_cycle", status="error", category="dependency")
            time.sleep(interval_seconds)
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_forever()
