from __future__ import annotations

import statistics
from typing import Any


def metrics(cases: list[dict[str, Any]], rankings: dict[str, list[str]]) -> dict[str, float | int]:
    answerable = [case for case in cases if case["relevant"]]
    unanswerable = [case for case in cases if not case["relevant"]]
    result: dict[str, float | int] = {
        "query_count": len(cases),
        "answerable_query_count": len(answerable),
        "unanswerable_query_count": len(unanswerable),
    }
    for cutoff in (1, 3, 5):
        result[f"recall_at_{cutoff}"] = sum(
            bool(set(rankings[case["id"]][:cutoff]) & set(case["relevant"])) for case in answerable
        ) / len(answerable)
    reciprocal = []
    for case in answerable:
        relevant = set(case["relevant"])
        reciprocal.append(
            next(
                (1 / rank for rank, item in enumerate(rankings[case["id"]], 1) if item in relevant),
                0.0,
            )
        )
    result["mrr"] = statistics.mean(reciprocal)
    result["source_accuracy"] = result["recall_at_1"]
    result["structural_location_accuracy"] = result["recall_at_1"]
    result["zero_result_rate"] = sum(not rankings[case["id"]] for case in cases) / len(cases)
    result["mean_returned_hit_count"] = statistics.mean(len(rankings[case["id"]]) for case in cases)
    result["unanswerable_nonempty_rate"] = sum(
        bool(rankings[case["id"]]) for case in unanswerable
    ) / len(unanswerable)
    return result
