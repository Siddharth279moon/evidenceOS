"""Real local query spans, W3C parent context, and safe metric/log boundaries."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from uuid import UUID, uuid4

import pytest
from celery import Celery
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import Engine, select, text

from evidenceos.answering.provider import UnavailableProvider
from evidenceos.answering.schemas import QuestionSubmission
from evidenceos.api.app import create_app
from evidenceos.config import Settings
from evidenceos.domain.enums import AnswerState, RetrievalMethod
from evidenceos.extraction.service import ExtractionProcessor
from evidenceos.indexing.outbox import CeleryIndexingPublisher
from evidenceos.intake.outbox import CeleryTaskPublisher
from evidenceos.intake.storage import ObjectStorageError
from evidenceos.observability import event, parent_context, span, timed, traceparent
from evidenceos.persistence.models import IngestionOutbox
from evidenceos.persistence.session import create_session_factory
from evidenceos.reranking.provider import HttpRerankerClient, RerankCandidate
from evidenceos.worker import process_ingestion

from .test_intake_api import MemoryStorage, setup_project, upload_document
from .test_p08_answering import _service

pytestmark = pytest.mark.integration


def _capture() -> InMemorySpanExporter:
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


def test_successful_grounded_query_trace_and_context(p02_engine: Engine) -> None:
    exporter = _capture()
    service, _, _, principal, project = _service(p02_engine)
    conversation = service.create_conversation(principal, project.id, None, "p12")
    with span("evidenceos.http") as root:
        parent = traceparent()
        assert parent is not None
        result = service.submit(
            principal,
            conversation.id,
            QuestionSubmission(
                question="What is the maximum pressure?",
                retrieval_configuration=RetrievalMethod.DENSE,
            ),
            "p12-" + uuid4().hex,
            "p12-query",
        )
    assert result.state == AnswerState.SUCCESS
    with span("evidenceos.worker.probe", parent=parent_context(parent)) as child:
        assert child.get_span_context().trace_id == root.get_span_context().trace_id
    names = {
        item.name
        for item in exporter.get_finished_spans()
        if item.context.trace_id == root.get_span_context().trace_id
    }
    assert {
        "evidenceos.http",
        "evidenceos.query",
        "evidenceos.authorization",
        "evidenceos.dense",
        "evidenceos.embedding",
        "evidenceos.evidence_package",
        "evidenceos.provider",
        "evidenceos.validation",
        "evidenceos.persistence",
        "evidenceos.worker.probe",
    } <= names


def test_provider_unavailable_is_an_explicit_outcome_without_usage(p02_engine: Engine) -> None:
    exporter = _capture()
    service, _, _, principal, project = _service(p02_engine)
    service.provider = UnavailableProvider()
    conversation = service.create_conversation(principal, project.id, None, "p12-unavailable")
    with span("evidenceos.http") as root:
        result = service.submit(
            principal,
            conversation.id,
            QuestionSubmission(
                question="What is the maximum pressure?",
                retrieval_configuration=RetrievalMethod.DENSE,
            ),
            "p12-unavailable-" + uuid4().hex,
            "p12-provider-unavailable",
        )
    assert result.state == AnswerState.FAILURE
    spans = [
        item
        for item in exporter.get_finished_spans()
        if item.context.trace_id == root.get_span_context().trace_id
        and item.name == "evidenceos.provider"
    ]
    assert len(spans) >= 1
    assert spans[0].attributes is not None
    assert spans[0].attributes["evidenceos.error_category"] == "not_configured"


def test_metrics_have_static_labels_and_logs_redact_content(p02_engine: Engine) -> None:
    application = create_app(session_factory=create_session_factory(p02_engine))
    with TestClient(application) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/metrics")
    assert response.status_code == 200
    body = response.text
    assert 'route="/health/live"' in body
    assert "evidenceos_http_requests_total" in body
    assert "evidenceos_stage_duration_seconds" in body
    assert "evidenceos_validation_outcomes_total" in body
    assert "project_id=" not in body and "user_id=" not in body
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("evidenceos.events")
    logger.addHandler(handler)
    try:
        event("synthetic_probe", status="ok", category="none")
        with pytest.raises(ValueError):
            event("synthetic_probe", category="secret bearer token")
    finally:
        logger.removeHandler(handler)
    record = json.loads(stream.getvalue())
    assert set(record) == {"event", "status", "category", "trace_id", "request_id"}
    assert "secret bearer token" not in stream.getvalue()


def test_failed_then_retried_ingestion_retains_api_trace(
    p02_engine: Engine, p02_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    exporter = _capture()
    with p02_engine.begin() as connection:
        connection.execute(text("TRUNCATE users, organizations CASCADE"))
    settings = Settings(
        _env_file=None,
        environment="test",
        postgres_dsn=p02_database_url,
        auth_signing_secret="integration-test-signing-secret-value",
    )
    storage = MemoryStorage()
    factory = create_session_factory(p02_engine)
    application = create_app(settings=settings, session_factory=factory, object_storage=storage)
    with TestClient(application) as client:
        _, token, project_id = setup_project(client)
        fixture = (
            Path(__file__).parents[1] / "fixtures" / "p05" / "native-text-table.pdf"
        ).read_bytes()
        response = upload_document(
            client, token, project_id, content=fixture, key="p12-traced-ingestion"
        )
        assert response.status_code == 201
        job_id = response.json()["ingestion_job"]["id"]
    with factory() as session:
        parent = session.scalar(
            select(IngestionOutbox.traceparent).where(
                IngestionOutbox.ingestion_job_id == UUID(job_id)
            )
        )
    assert parent is not None
    processor = ExtractionProcessor(settings, factory, storage)
    original_read = storage.read_bytes

    def unavailable(key: str, max_bytes: int) -> bytes:
        raise ObjectStorageError("synthetic secret provider payload")

    monkeypatch.setattr(storage, "read_bytes", unavailable)
    monkeypatch.setattr("evidenceos.worker.build_processor", lambda: processor)
    monkeypatch.setattr(process_ingestion, "retry", lambda **_: RuntimeError("retry requested"))
    process_ingestion.push_request(headers={"traceparent": parent}, retries=0)
    try:
        with pytest.raises(RuntimeError, match="retry requested"):
            process_ingestion.run(job_id)
    finally:
        process_ingestion.pop_request()
    monkeypatch.setattr(storage, "read_bytes", original_read)
    process_ingestion.push_request(headers={"traceparent": parent}, retries=1)
    try:
        assert process_ingestion.run(job_id) == "ready"
    finally:
        process_ingestion.pop_request()
    trace_id = int(parent.split("-")[1], 16)
    captured = [item for item in exporter.get_finished_spans() if item.context.trace_id == trace_id]
    names = {item.name for item in captured}
    assert {
        "evidenceos.http",
        "evidenceos.worker.ingestion",
        "evidenceos.ingestion",
        "evidenceos.parsing",
        "evidenceos.persistence",
    } <= names
    worker_spans = [item for item in captured if item.name == "evidenceos.worker.ingestion"]
    assert len(worker_spans) == 2
    assert all(item.parent and item.parent.trace_id == trace_id for item in worker_spans)


def test_outbox_and_internal_http_forward_only_trace_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _capture()
    sent: list[dict[str, str]] = []

    class FakeCelery:
        def send_task(self, name: str, *, args: list[str], headers: dict[str, str]) -> object:
            del name, args
            sent.append(headers)
            return SimpleNamespace(id=uuid4())

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "description": {},
                "scores": [
                    {
                        "chunk_id": str(candidate.chunk_id),
                        "score": 1.0,
                        "original_query_tokens": 1,
                        "original_candidate_tokens": 1,
                        "scored_query_tokens": 1,
                        "scored_candidate_tokens": 1,
                        "truncated": False,
                    }
                ],
            }

    class FakeHttpClient:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> FakeHttpClient:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def post(self, url: str, *, json: object, headers: dict[str, str]) -> FakeResponse:
            del url, json
            sent.append(headers)
            return FakeResponse()

    monkeypatch.setattr("evidenceos.reranking.provider.httpx.Client", FakeHttpClient)
    candidate = RerankCandidate(uuid4(), None, "synthetic evidence")
    with span("evidenceos.http"):
        parent = traceparent()
        assert parent is not None
        app = cast(Celery, FakeCelery())
        CeleryTaskPublisher(app).publish(uuid4(), parent)
        CeleryIndexingPublisher(app).publish(uuid4(), parent)
        HttpRerankerClient("http://reranker", timeout_seconds=1, candidate_limit=1).score(
            "synthetic", [candidate]
        )
    assert sent == [{"traceparent": parent}] * 3


def test_trace_exception_payload_is_redacted() -> None:
    exporter = _capture()

    def unsafe_provider() -> None:
        raise RuntimeError("synthetic secret source text must not escape")

    with pytest.raises(RuntimeError):
        timed("provider", unsafe_provider)
    captured = exporter.get_finished_spans()[-1]
    assert captured.name == "evidenceos.provider"
    assert captured.events == ()
    assert captured.attributes is not None
    assert captured.attributes["evidenceos.error_category"] == "failure"
    assert "synthetic secret" not in str(captured.attributes)
