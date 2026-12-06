"""Bounded, content-free metrics, traces and structured events for P12."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from functools import wraps
from typing import ParamSpec, TypeVar

from opentelemetry import propagate, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import Engine

_LOG = logging.getLogger("evidenceos.events")
_REQUEST_ID: ContextVar[str] = ContextVar("evidenceos_request_id", default="none")
_STARTED = False
_EVENT = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_STAGES = frozenset(
    {
        "authorization",
        "query",
        "query_plan",
        "lexical",
        "dense",
        "embedding",
        "fusion",
        "filters",
        "reranking",
        "evidence_package",
        "provider",
        "validation",
        "persistence",
        "ingestion",
        "parsing",
        "indexing",
        "dispatch",
        "cleanup",
    }
)
P = ParamSpec("P")
R = TypeVar("R")

REQUESTS = Counter("evidenceos_http_requests_total", "HTTP requests", ["route", "method", "status"])
REQUEST_LATENCY = Histogram(
    "evidenceos_http_request_duration_seconds",
    "HTTP request duration",
    ["route", "method"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
STAGE_LATENCY = Histogram(
    "evidenceos_stage_duration_seconds",
    "Bounded processing stage duration",
    ["stage", "outcome"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 15, 60),
)
RETRIEVAL_HITS = Histogram(
    "evidenceos_retrieval_hits",
    "Authorized retrieval result count",
    ["method"],
    buckets=(0, 1, 2, 3, 5, 10, 20, 50),
)
INGESTION = Counter("evidenceos_ingestion_jobs_total", "Terminal ingestion outcomes", ["outcome"])
WORKER_EVENTS = Counter(
    "evidenceos_worker_events_total", "Worker retry, failure and timeout events", ["task", "event"]
)
ANSWER_OUTCOMES = Counter("evidenceos_answer_outcomes_total", "Answer outcomes", ["outcome"])
VALIDATION_OUTCOMES = Counter(
    "evidenceos_validation_outcomes_total", "Answer validation results", ["outcome"]
)
PROVIDER_TOKENS = Counter(
    "evidenceos_provider_tokens_total", "Tokens reported by provider response", ["direction"]
)
QUEUE_DEPTH = Gauge("evidenceos_queue_depth", "Pending durable outbox rows", ["queue"])
QUEUE_AGE = Gauge("evidenceos_queue_oldest_age_seconds", "Oldest pending outbox age", ["queue"])
POOL_CHECKED_OUT = Gauge(
    "evidenceos_db_pool_checked_out", "Checked-out database connections", ["process"]
)
POOL_SIZE = Gauge("evidenceos_db_pool_size", "Database pool connections", ["process"])


def setup_telemetry(service: str, endpoint: str | None) -> None:
    global _STARTED
    if _STARTED:
        _LOG.disabled = False
        _LOG.setLevel(logging.INFO)
        return
    if endpoint:
        provider = TracerProvider(resource=Resource.create({"service.name": service}))
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces"))
        )
        trace.set_tracer_provider(provider)
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    _LOG.addHandler(handler)
    _LOG.disabled = False
    _LOG.setLevel(logging.INFO)
    _LOG.propagate = False
    _STARTED = True


def set_request_id(value: str) -> Token[str]:
    return _REQUEST_ID.set(value)


def reset_request_id(token: Token[str]) -> None:
    _REQUEST_ID.reset(token)


def traceparent() -> str | None:
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier.get("traceparent")


def parent_context(value: str | None) -> Context | None:
    return propagate.extract({"traceparent": value}) if value else None


@contextmanager
def span(name: str, *, parent: Context | None = None) -> Iterator[Span]:
    tracer = trace.get_tracer("evidenceos")
    with tracer.start_as_current_span(
        name, context=parent, record_exception=False, set_status_on_exception=False
    ) as current:
        yield current


def measured(stage: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    if stage not in _STAGES:
        raise ValueError("unknown telemetry stage")

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
            started = time.perf_counter()
            outcome = "ok"
            with span("evidenceos." + stage) as current:
                try:
                    return function(*args, **kwargs)
                except BaseException as exc:
                    outcome = "error"
                    current.set_attribute("evidenceos.outcome", "error")
                    category = getattr(exc, "category", "failure")
                    current.set_attribute(
                        "evidenceos.error_category",
                        category
                        if isinstance(category, str) and _EVENT.fullmatch(category)
                        else "failure",
                    )
                    raise
                finally:
                    STAGE_LATENCY.labels(stage, outcome).observe(time.perf_counter() - started)

        return wrapped

    return decorate


def timed(stage: str, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    if stage not in _STAGES:
        raise ValueError("unknown telemetry stage")
    started = time.perf_counter()
    outcome = "ok"
    with span("evidenceos." + stage) as current:
        try:
            return function(*args, **kwargs)
        except BaseException as exc:
            outcome = "error"
            current.set_attribute("evidenceos.outcome", "error")
            category = getattr(exc, "category", "failure")
            current.set_attribute(
                "evidenceos.error_category",
                category if isinstance(category, str) and _EVENT.fullmatch(category) else "failure",
            )
            raise
        finally:
            STAGE_LATENCY.labels(stage, outcome).observe(time.perf_counter() - started)


def event(name: str, *, status: str = "ok", category: str = "none") -> None:
    if not all(_EVENT.fullmatch(item) for item in (name, status, category)):
        raise ValueError("telemetry event contains an unsafe field")
    context = trace.get_current_span().get_span_context()
    _LOG.info(
        json.dumps(
            {
                "event": name,
                "status": status,
                "category": category,
                "trace_id": format(context.trace_id, "032x") if context.is_valid else None,
                "request_id": _REQUEST_ID.get(),
            },
            separators=(",", ":"),
        )
    )


def pool(engine: Engine, process: str) -> None:
    connection_pool = engine.pool
    if hasattr(connection_pool, "checkedout") and hasattr(connection_pool, "size"):
        POOL_CHECKED_OUT.labels(process).set(connection_pool.checkedout())
        POOL_SIZE.labels(process).set(connection_pool.size())


def metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
