from __future__ import annotations

import json
from pathlib import Path

import pytest

from evidenceos.evaluation.p07 import (
    FAILURE_PRECEDENCE,
    canonical_hash,
    classify_failures,
    load_and_validate,
    metrics,
    paired_bootstrap,
)


def test_frozen_benchmark_hash_labels_and_split_separation() -> None:
    manifest = json.loads(Path("evaluation/p07/manifest-v2.json").read_text(encoding="utf-8"))
    data = load_and_validate(
        Path("evaluation/p07/benchmark-v2.json"), manifest["canonical_dataset_sha256"]
    )
    assert (
        canonical_hash(data) == "cdec37a4834f838e35f285b47e0e03ed2bbf2ab3fbf7d742a5133204c89ee9e5"
    )
    development = {case["id"] for case in data["cases"] if case["split"] == "development"}
    held_out = {case["id"] for case in data["cases"] if case["split"] == "held_out"}
    assert len(development) == 36 and len(held_out) == 24 and development.isdisjoint(held_out)
    assert manifest["selected_rrf_parameters"] == {
        "candidate_depth": 10,
        "dense_weight": 1.0,
        "lexical_weight": 1.0,
        "rank_constant": 60,
    }


def test_metrics_unanswerable_failure_and_paired_comparison() -> None:
    cases = [
        {
            "id": "a",
            "relevant": ["gold"],
            "graded": {"gold": 3},
            "failure_annotation": "wrong_document",
        },
        {
            "id": "u",
            "relevant": [],
            "graded": {},
            "failure_annotation": "unanswerable_returned_evidence",
        },
    ]
    left = {"a": ["wrong", "gold"], "u": []}
    right = {"a": ["gold"], "u": ["wrong"]}
    assert metrics(cases, left)["mrr"] == pytest.approx(0.5)
    assert metrics(cases, right)["unanswerable_nonempty_rate"] == 1
    report = classify_failures(cases, right)
    assert report["counts"] == {"no_failure": 1, "unanswerable_returned_evidence": 1}
    comparison = paired_bootstrap(cases, left, right, rounds=100)
    assert comparison["mean_delta"] == pytest.approx(0.5)
    assert FAILURE_PRECEDENCE[0] == "metadata_filter_error"
