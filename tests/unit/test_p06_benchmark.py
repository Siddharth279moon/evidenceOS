from __future__ import annotations

import json
from pathlib import Path

import pytest

from evidenceos.evaluation.retrieval import metrics


def test_development_fixture_is_predeclared_bounded_and_separate() -> None:
    payload = json.loads(Path("evaluation/p06/development.json").read_text(encoding="utf-8"))
    assert payload["split"] == "development"
    assert len(payload["queries"]) >= 20
    assert sum(bool(case["relevant"]) for case in payload["queries"]) == 25
    assert sum(not case["relevant"] for case in payload["queries"]) == 3
    corpus_ids = {item["id"] for item in payload["corpus"]}
    assert all(set(case["relevant"]) <= corpus_ids for case in payload["queries"])


def test_metric_definitions_handle_multiple_relevance_and_empty_results() -> None:
    cases = [
        {"id": "one", "relevant": ["a", "b"]},
        {"id": "two", "relevant": ["c"]},
        {"id": "missing", "relevant": []},
    ]
    result = metrics(cases, {"one": ["x", "b"], "two": [], "missing": []})
    assert result["recall_at_1"] == 0
    assert result["recall_at_3"] == pytest.approx(0.5)
    assert result["mrr"] == pytest.approx(0.25)
    assert result["zero_result_rate"] == pytest.approx(2 / 3)
    assert result["unanswerable_nonempty_rate"] == 0


def test_machine_readable_results_have_required_metrics() -> None:
    payload = json.loads(Path("evaluation/p06/results.json").read_text(encoding="utf-8"))
    assert payload["dataset"]["split"] == "development"
    for baseline in ("lexical", "exact_dense"):
        assert {
            "recall_at_1",
            "recall_at_3",
            "recall_at_5",
            "mrr",
            "source_accuracy",
            "structural_location_accuracy",
        } <= payload[baseline].keys()
