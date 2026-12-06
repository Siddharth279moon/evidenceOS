from __future__ import annotations

from uuid import uuid4

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from evidenceos.domain.enums import IngestionErrorCategory
from evidenceos.indexing.embeddings import TransientEmbeddingError
from evidenceos.intake.storage import ObjectStorageError
from evidenceos.worker import celery_app, process_indexing, process_ingestion, settings


def test_worker_is_replay_safe_and_bounded() -> None:
    assert celery_app.conf.task_ignore_result is True
    assert celery_app.conf.broker_connection_retry_on_startup is True
    assert str(celery_app.conf.broker_url).startswith("redis://")
    assert "evidenceos.process_ingestion" in celery_app.tasks
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_acks_on_failure_or_timeout is False
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.accept_content == ["json"]


class StubProcessor:
    def __init__(self, failure: BaseException | None = None) -> None:
        self.failure = failure
        self.failed: list[tuple[object, IngestionErrorCategory, str]] = []

    def process(self, job_id: object) -> str:
        del job_id
        if self.failure is not None:
            raise self.failure
        return "needs_review"

    def fail_dependency(self, job_id: object, category: IngestionErrorCategory, code: str) -> None:
        self.failed.append((job_id, category, code))


def test_transient_storage_error_retries_with_bounded_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processor = StubProcessor(ObjectStorageError("redacted storage failure"))
    retry_error = RuntimeError("celery retry signal")
    captured: dict[str, object] = {}
    monkeypatch.setattr("evidenceos.worker.build_processor", lambda: processor)

    def retry(**kwargs: object) -> BaseException:
        captured.update(kwargs)
        return retry_error

    monkeypatch.setattr(process_ingestion, "retry", retry)
    with pytest.raises(RuntimeError, match="celery retry signal"):
        process_ingestion.run(str(uuid4()))
    assert 2 <= int(captured["countdown"]) <= 3
    assert captured["max_retries"] == settings.ingestion_max_attempts - 1
    assert processor.failed == []


def test_retry_exhaustion_and_timeout_become_safe_terminal_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id = uuid4()
    exhausted = StubProcessor(ObjectStorageError("must not escape"))
    monkeypatch.setattr("evidenceos.worker.build_processor", lambda: exhausted)
    process_ingestion.push_request(retries=settings.ingestion_max_attempts - 1)
    try:
        assert process_ingestion.run(str(job_id)) == "failed"
    finally:
        process_ingestion.pop_request()
    assert exhausted.failed == [
        (
            job_id,
            IngestionErrorCategory.TRANSIENT_DEPENDENCY,
            "STORAGE_RETRY_EXHAUSTED",
        )
    ]

    timed_out = StubProcessor(SoftTimeLimitExceeded())
    monkeypatch.setattr("evidenceos.worker.build_processor", lambda: timed_out)
    assert process_ingestion.run(str(job_id)) == "failed"
    assert timed_out.failed == [(job_id, IngestionErrorCategory.TIMEOUT, "PROCESSING_TIMEOUT")]


def test_indexing_retry_exhaustion_marks_terminal_without_redelivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid4()
    terminal: list[tuple[object, str]] = []

    class StubIndexingProcessor:
        def process(self, value: object) -> str:
            del value
            raise TransientEmbeddingError("synthetic provider payload must not escape")

        def fail_dependency(self, value: object, code: str) -> None:
            terminal.append((value, code))

    monkeypatch.setattr(
        "evidenceos.worker.IndexingProcessor", lambda *args, **kwargs: StubIndexingProcessor()
    )
    process_indexing.push_request(retries=2)
    try:
        assert process_indexing.run(str(run_id)) == "failed"
    finally:
        process_indexing.pop_request()
    assert terminal == [(run_id, "EMBEDDING_RETRY_EXHAUSTED")]
