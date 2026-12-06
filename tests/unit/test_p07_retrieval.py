from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from evidenceos.reranking.provider import (
    DeterministicReranker,
    HttpRerankerClient,
    InvalidRerankerOutput,
    RerankCandidate,
    RerankerTimeout,
    RerankScore,
    validate_scores,
)
from evidenceos.retrieval.filters import PageRange, RetrievalFilters
from evidenceos.retrieval.fusion import RRFConfig, reciprocal_rank_fusion


@dataclass(frozen=True)
class Candidate:
    chunk_id: UUID


def test_rrf_hand_calculation_and_component_only_candidates() -> None:
    a, b, c = Candidate(uuid4()), Candidate(uuid4()), Candidate(uuid4())
    result = reciprocal_rank_fusion([a, b], [b, c], RRFConfig(rank_constant=10))
    assert result[0].candidate == b
    assert result[0].fused_score == pytest.approx(1 / 12 + 1 / 11)
    assert {item.candidate for item in result} == {a, b, c}
    assert next(item for item in result if item.candidate == a).dense_rank is None


@pytest.mark.parametrize(
    "config",
    [
        RRFConfig(rank_constant=30),
        RRFConfig(lexical_weight=2, dense_weight=0.5),
        RRFConfig(lexical_depth=1, dense_depth=1, maximum_union=1),
    ],
)
def test_rrf_is_parameterized_bounded_and_deterministic(config: RRFConfig) -> None:
    candidates = [Candidate(uuid4()) for _ in range(3)]
    first = reciprocal_rank_fusion(candidates, list(reversed(candidates)), config)
    assert first == reciprocal_rank_fusion(candidates, list(reversed(candidates)), config)
    assert len(first) <= config.maximum_union


def test_rrf_deduplicates_and_accepts_empty_components() -> None:
    candidate = Candidate(uuid4())
    assert len(reciprocal_rank_fusion([candidate, candidate], [], RRFConfig())) == 1
    assert len(reciprocal_rank_fusion([], [candidate], RRFConfig())) == 1
    assert reciprocal_rank_fusion([], [], RRFConfig()) == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"rank_constant": 0},
        {"lexical_weight": 0},
        {"dense_weight": math.inf},
        {"lexical_depth": 0},
        {"maximum_union": 201},
    ],
)
def test_rrf_rejects_invalid_parameters(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        RRFConfig(**kwargs)  # type: ignore[arg-type]


def test_filters_are_closed_bounded_canonical_and_hashed() -> None:
    document_id = uuid4()
    filters = RetrievalFilters(
        document_ids=[document_id],
        document_roles=["reference_standard"],
        page_range=PageRange(start=2, end=4),
        section_path=["Safety", "Isolation"],
        extraction_methods=["ocr"],
        quality_states=["medium"],
        language="en",
    )
    assert filters.digest() == filters.digest()
    assert filters.canonical()["document_ids"] == [str(document_id)]
    with pytest.raises(ValidationError):
        RetrievalFilters.model_validate({"organization_id": str(uuid4())})
    with pytest.raises(ValidationError):
        RetrievalFilters(page_numbers=[1], page_range=PageRange(start=1, end=2))
    with pytest.raises(ValidationError):
        RetrievalFilters(document_ids=[document_id, document_id])
    with pytest.raises(ValidationError):
        RetrievalFilters(language="de")  # type: ignore[arg-type]


def test_reranker_deterministic_and_output_validation() -> None:
    candidates = [RerankCandidate(uuid4(), "Section", "alpha beta") for _ in range(2)]
    scores = DeterministicReranker().score("alpha", candidates)
    assert scores == DeterministicReranker().score("alpha", candidates)
    validate_scores(candidates, scores)
    with pytest.raises(InvalidRerankerOutput):
        validate_scores(candidates, scores[:1])
    with pytest.raises(InvalidRerankerOutput):
        validate_scores(candidates, [scores[0], scores[0]])
    bad = RerankScore(candidates[0].chunk_id, math.inf, 1, 1, 1, 1, False)
    with pytest.raises(InvalidRerankerOutput):
        validate_scores(candidates[:1], [bad])


class DelayedHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        time.sleep(1.0)
        self.send_response(200)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        del format, args


class MalformedHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        body = b'{"scores": [{"unexpected": true}]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        del format, args


def test_real_http_timeout_boundary() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), DelayedHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = HttpRerankerClient(
            f"http://127.0.0.1:{server.server_port}", timeout_seconds=0.02, candidate_limit=20
        )
        candidate = RerankCandidate(uuid4(), None, "bounded evidence")
        started = time.perf_counter()
        with pytest.raises(RerankerTimeout):
            client.score("query", [candidate])
        assert time.perf_counter() - started < 0.75
    finally:
        server.shutdown()


def test_real_http_malformed_response_is_rejected_completely() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), MalformedHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = HttpRerankerClient(
            f"http://127.0.0.1:{server.server_port}", timeout_seconds=1, candidate_limit=20
        )
        with pytest.raises(InvalidRerankerOutput):
            client.score("query", [RerankCandidate(uuid4(), None, "bounded evidence")])
    finally:
        server.shutdown()
