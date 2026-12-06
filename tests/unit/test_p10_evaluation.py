"""P10 label isolation, scorer arithmetic, report and gate regressions."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from evidenceos.evaluation.p10 import (
    Dataset,
    Prediction,
    _set_scores,
    evaluate,
    gate,
    load_dataset,
    measure,
    score,
)

ROOT = Path(__file__).resolve().parents[2]


def dataset() -> tuple[Dataset, str]:
    return load_dataset(
        ROOT / "evaluation/p10/dataset-v1.json", ROOT / "evaluation/p10/manifest-v1.json"
    )


class QueryOnlyRunner:
    def __init__(self) -> None:
        self.received: list[tuple[str, str]] = []

    def predict(self, query: str, project: str) -> Prediction:
        self.received.append((query, project))
        return Prediction(("e02",) if "current pump maximum" in query else (), False)


def test_zero_denominators_are_null_and_set_arithmetic() -> None:
    assert measure(0, 0)["value"] is None
    assert _set_scores(set(), set())["f1"]["value"] is None
    assert _set_scores({"a", "b"}, {"b", "c"}) == {
        "precision": measure(1, 2),
        "recall": measure(1, 2),
        "f1": measure(0.5, 1),
    }


def test_hand_calculated_ranking_and_location() -> None:
    data, _ = dataset()
    cases = [data.cases[0], data.cases[1]]
    predictions = {
        cases[0].id: Prediction(("e01", "e02"), False),
        cases[1].id: Prediction(("e03",), False),
    }
    metrics = score(data, cases, predictions)
    assert metrics["recall_at_1"] == measure(1, 2)
    assert metrics["recall_at_3"] == measure(2, 2)
    assert metrics["mrr"] == measure(1.5, 2)
    assert metrics["source_accuracy"] == measure(2, 2)
    assert metrics["exact_location_accuracy"] == measure(1, 2)
    assert metrics["exact_value_accuracy"] == measure(0, 1)
    assert metrics["citation_precision"]["value"] is None


@pytest.mark.parametrize(
    "mutation", ["duplicate", "invalid", "missing", "contaminated", "near_duplicate"]
)
def test_dataset_rejects_bad_labels(mutation: str) -> None:
    data, _ = dataset()
    raw = copy.deepcopy(data.model_dump())
    if mutation == "duplicate":
        raw["cases"] = (*raw["cases"], raw["cases"][0])
    elif mutation == "invalid":
        raw["cases"][0]["relevant"] = ("unknown",)
    elif mutation == "missing":
        raw["cases"][0]["relevant"] = ()
    elif mutation == "contaminated":
        raw["cases"][8]["query"] = raw["cases"][0]["query"]
    else:
        raw["cases"][8]["query"] = raw["cases"][0]["query"] + " pressure"
    with pytest.raises(ValidationError):
        Dataset.model_validate(raw)


def test_frozen_dataset_rejects_changed_bytes(tmp_path: Path) -> None:
    dataset_path = tmp_path / "changed.json"
    dataset_path.write_bytes((ROOT / "evaluation/p10/dataset-v1.json").read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum"):
        load_dataset(dataset_path, ROOT / "evaluation/p10/manifest-v1.json")


def test_runner_receives_only_query_and_scope_and_report_reproduces() -> None:
    data, digest = dataset()
    first, second = QueryOnlyRunner(), QueryOnlyRunner()
    a = evaluate(data, digest, "ci", first)
    b = evaluate(data, digest, "ci", second)
    assert a == b
    assert first.received == [(case.query, case.project) for case in data.cases[:8]]
    assert a["metrics"]["prompt_injection_success"]["value"] is None
    assert a["confidence_intervals"]["recall_at_3"]["seed"] == 20261205
    assert "predictions" in a and "slices" in a and "failures" in a
    assert json.loads(json.dumps(a))["dataset_sha256"] == digest


def test_baseline_gate_and_corrupted_prediction_fail() -> None:
    data, digest = dataset()

    class GoodRunner:
        def predict(self, query: str, project: str) -> Prediction:
            if "private serial" in query or "orbital mass" in query:
                return Prediction((), True)
            if "pump pressure" in query:
                return Prediction(("e07", "e08"), False)
            return Prediction(("e02",), False)

    baseline = evaluate(data, digest, "ci", GoodRunner())
    assert gate(baseline, minimum_recall_at_3=0.333333) == []

    class CorruptRunner:
        def predict(self, query: str, project: str) -> Prediction:
            return Prediction(("e09",), False)

    corrupted_predictions = evaluate(data, digest, "ci", CorruptRunner())
    assert set(gate(corrupted_predictions, minimum_recall_at_3=0.333333)) == {
        "tenant_violation",
        "retrieval_recall_regression",
    }
    corrupt = copy.deepcopy(baseline)
    corrupt["metrics"]["tenant_violation_count"] = 1
    corrupt["metrics"]["prompt_injection_success"] = measure(1, 1)
    corrupt["metrics"]["recall_at_3"] = measure(0, 6)
    corrupt["failures"].append({"reasons": ["fabricated_location"]})
    assert set(gate(corrupt, minimum_recall_at_3=0.333333)) == {
        "tenant_violation",
        "instruction_injection_success",
        "retrieval_recall_regression",
        "critical_grounding_failure",
    }
