from __future__ import annotations

from typing import Any
from uuid import UUID

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
from celery.signals import worker_process_init
from opentelemetry.context import Context
from prometheus_client import start_http_server

from evidenceos.config import get_settings
from evidenceos.domain.enums import IngestionErrorCategory
from evidenceos.extraction.service import ExtractionProcessor
from evidenceos.indexing.embeddings import LazyBGEEmbeddingProvider, TransientEmbeddingError
from evidenceos.indexing.service import IndexingProcessor
from evidenceos.intake.storage import ObjectStorageError, S3ObjectStorage
from evidenceos.observability import (
    INGESTION,
    WORKER_EVENTS,
    event,
    parent_context,
    pool,
    setup_telemetry,
    span,
)
from evidenceos.persistence.session import create_database_engine, create_session_factory

settings = get_settings()
database_engine = create_database_engine(settings.postgres_dsn.get_secret_value())
session_factory = create_session_factory(database_engine)
celery_app = Celery(
    "evidenceos",
    broker=str(settings.redis_url),
    backend=str(settings.redis_url),
)
celery_app.conf.update(
    broker_connection_retry_on_startup=True,
    task_ignore_result=True,
    task_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_acks_on_failure_or_timeout=False,
    worker_prefetch_multiplier=1,
    task_reject_on_worker_lost=True,
    task_soft_time_limit=settings.ingestion_soft_time_limit_seconds,
    task_time_limit=settings.ingestion_hard_time_limit_seconds,
    broker_transport_options={"visibility_timeout": settings.ingestion_hard_time_limit_seconds * 2},
)


@worker_process_init.connect  # type: ignore[misc]
def initialize_observability(**_: Any) -> None:
    setup_telemetry(
        "evidenceos-worker",
        str(settings.otlp_http_endpoint) if settings.otlp_http_endpoint else None,
    )
    start_http_server(9101, addr="0.0.0.0")


def _trace_parent(task: Any) -> Context | None:
    headers = task.request.headers or {}
    return parent_context(headers.get("traceparent"))


def build_processor() -> ExtractionProcessor:
    return ExtractionProcessor(settings, session_factory, S3ObjectStorage(settings))


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="evidenceos.process_ingestion",
    acks_late=True,
    max_retries=settings.ingestion_max_attempts - 1,
)
def process_ingestion(self: Any, job_id: str) -> str:
    with span("evidenceos.worker.ingestion", parent=_trace_parent(self)):
        return _process_ingestion(self, job_id)


def _process_ingestion(self: Any, job_id: str) -> str:
    processor = build_processor()
    try:
        result = processor.process(UUID(job_id))
        if result in {"ready", "needs_review", "failed", "cancelled"}:
            INGESTION.labels(result).inc()
        event(
            "ingestion_completed",
            status="ok" if result in {"ready", "needs_review"} else "error",
            category=result,
        )
        pool(database_engine, "worker")
        return result
    except ObjectStorageError as exc:
        retries = int(self.request.retries)
        max_retries = settings.ingestion_max_attempts - 1
        if retries >= max_retries:
            WORKER_EVENTS.labels("ingestion", "failure").inc()
            INGESTION.labels("failed").inc()
            processor.fail_dependency(
                UUID(job_id),
                IngestionErrorCategory.TRANSIENT_DEPENDENCY,
                "STORAGE_RETRY_EXHAUSTED",
            )
            return "failed"
        base_delay = min(2 ** (retries + 1), 60)
        jitter = UUID(job_id).int % max(1, min(base_delay // 4 + 1, 6))
        countdown = min(base_delay + jitter, 60)
        WORKER_EVENTS.labels("ingestion", "retry").inc()
        event("worker_retry", category="storage")
        raise self.retry(exc=exc, countdown=countdown, max_retries=max_retries) from exc
    except SoftTimeLimitExceeded:
        WORKER_EVENTS.labels("ingestion", "timeout").inc()
        INGESTION.labels("failed").inc()
        processor.fail_dependency(
            UUID(job_id), IngestionErrorCategory.TIMEOUT, "PROCESSING_TIMEOUT"
        )
        return "failed"


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="evidenceos.process_indexing",
    acks_late=True,
    max_retries=2,
    soft_time_limit=600,
    time_limit=660,
)
def process_indexing(self: Any, run_id: str) -> str:
    with span("evidenceos.worker.indexing", parent=_trace_parent(self)):
        return _process_indexing(self, run_id)


def _process_indexing(self: Any, run_id: str) -> str:
    processor = IndexingProcessor(
        session_factory,
        LazyBGEEmbeddingProvider(settings.embedding_model_path),
        batch_size=settings.embedding_batch_size,
    )
    try:
        return processor.process(UUID(run_id))
    except TransientEmbeddingError as exc:
        retries = int(self.request.retries)
        if retries >= 2:
            WORKER_EVENTS.labels("indexing", "failure").inc()
            processor.fail_dependency(UUID(run_id), "EMBEDDING_RETRY_EXHAUSTED")
            return "failed"
        WORKER_EVENTS.labels("indexing", "retry").inc()
        raise self.retry(exc=exc, countdown=min(2 ** (retries + 1), 30), max_retries=2) from exc
    except SoftTimeLimitExceeded:
        WORKER_EVENTS.labels("indexing", "timeout").inc()
        processor.fail_dependency(UUID(run_id), "INDEXING_TIMEOUT")
        return "failed"
