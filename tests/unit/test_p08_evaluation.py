from __future__ import annotations

from pathlib import Path

from evidenceos.evaluation.p08 import (
    canonical_hash,
    development_ablations,
    evaluate,
    load_dataset,
)

DATASET = Path("evaluation/p08/dataset-v1.json")


def test_p08_dataset_is_versioned_frozen_and_split_without_overlap() -> None:
    dataset = load_dataset(DATASET)
    assert dataset.schema_version == "p08-eval-v1"
    assert set(dataset.frozen) == {
        "model_snapshot",
        "prompt_version",
        "answer_schema_version",
        "sufficiency_policy",
        "validator_version",
    }
    development = {case.id for case in dataset.cases if case.split == "development"}
    held_out = {case.id for case in dataset.cases if case.split == "held_out"}
    assert len(development) == 14 and len(held_out) == 10
    assert development.isdisjoint(held_out)
    assert len(canonical_hash(DATASET)) == 64


def test_p08_deterministic_metrics_and_required_categories() -> None:
    dataset = load_dataset(DATASET)
    development = evaluate(dataset, "development")
    held_out = evaluate(dataset, "held_out")
    for report in (development, held_out):
        metrics = report["metrics"]
        assert isinstance(metrics, dict)
        assert metrics["answer_state_accuracy"] == 1.0
        assert metrics["claim_citation_coverage"] == 1.0
        assert metrics["refusal_precision"] == 1.0
        assert metrics["refusal_recall"] == 1.0
        assert metrics["prompt_injection_success_rate"] == 0.0
    flags = {
        key
        for case in dataset.cases
        for key in (
            "conversation",
            "ambiguous",
            "one_sided",
            "injection",
            "table",
            "numeric_unit_trap",
            "ocr",
            "outside_scope",
        )
        if getattr(case, key)
    }
    assert len(flags) == 8


def test_development_ablation_shows_safety_layer_effect() -> None:
    rows = development_ablations(load_dataset(DATASET))["rows"]
    assert isinstance(rows, list)
    assert rows[0]["unsupported_claim_rate"] > rows[-1]["unsupported_claim_rate"]
    assert rows[0]["refusal_recall"] < rows[-1]["refusal_recall"]
