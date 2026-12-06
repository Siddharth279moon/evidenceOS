from __future__ import annotations

import hashlib
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, cast

FAILURE_PRECEDENCE = (
    "metadata_filter_error",
    "no_relevant_evidence",
    "relevant_candidate_lost_before_reranking",
    "reranker_demoted_relevant_candidate",
    "wrong_document",
    "wrong_page_or_structure",
    "table_context_loss",
    "unit_or_context_mismatch",
    "semantic_similarity_over_lexical_specificity",
    "broad_section_over_specific_value",
    "unanswerable_returned_evidence",
    "no_failure",
)


def canonical_hash(data: dict[str, Any]) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def load_and_validate(path: Path, expected_hash: str) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if canonical_hash(data) != expected_hash or not data.get("frozen"):
        raise ValueError("benchmark is not the expected frozen dataset")
    corpus_ids = {item["id"] for item in data["corpus"]}
    case_ids: set[str] = set()
    for case in data["cases"]:
        if case["id"] in case_ids or case["split"] not in {"development", "held_out"}:
            raise ValueError("invalid case identity or split")
        case_ids.add(case["id"])
        if not set(case["relevant"]) <= corpus_ids:
            raise ValueError("relevance label references missing evidence")
        if set(case["relevant"]) != set(case["accepted_quotes"]):
            raise ValueError("answerable cases require exact accepted spans")
    return cast(dict[str, Any], data)


def metrics(cases: list[dict[str, Any]], rankings: dict[str, list[str]]) -> dict[str, float | int]:
    answerable = [case for case in cases if case["relevant"]]
    unanswerable = [case for case in cases if not case["relevant"]]
    result: dict[str, float | int] = {
        "case_count": len(cases),
        "answerable_count": len(answerable),
        "unanswerable_count": len(unanswerable),
    }
    for cutoff in (1, 3, 5):
        recalls = [bool(set(rankings[c["id"]][:cutoff]) & set(c["relevant"])) for c in answerable]
        result[f"recall_at_{cutoff}"] = statistics.mean(recalls) if recalls else 0.0
        evidence = [
            len(set(rankings[c["id"]][:cutoff]) & set(c["relevant"])) / len(c["relevant"])
            for c in answerable
        ]
        result[f"evidence_recall_at_{cutoff}"] = statistics.mean(evidence) if evidence else 0.0
    rr, ndcg = [], []
    for case in answerable:
        ranked = rankings[case["id"]]
        relevant = set(case["relevant"])
        rr.append(next((1 / i for i, item in enumerate(ranked, 1) if item in relevant), 0.0))
        dcg = sum(
            (2 ** case["graded"].get(item, 0) - 1) / math.log2(i + 1)
            for i, item in enumerate(ranked[:5], 1)
        )
        ideal = sum(
            (2**grade - 1) / math.log2(i + 1)
            for i, grade in enumerate(sorted(case["graded"].values(), reverse=True)[:5], 1)
        )
        ndcg.append(dcg / ideal if ideal else 0.0)
    result.update(
        {
            "mrr": statistics.mean(rr) if rr else 0.0,
            "ndcg_at_5": statistics.mean(ndcg) if ndcg else 0.0,
            "source_accuracy": statistics.mean(
                [
                    bool(rankings[c["id"]][:1]) and rankings[c["id"]][0] in c["relevant"]
                    for c in answerable
                ]
            )
            if answerable
            else 0.0,
            "location_accuracy": statistics.mean(
                [
                    bool(rankings[c["id"]][:1]) and rankings[c["id"]][0] in c["relevant"]
                    for c in answerable
                ]
            )
            if answerable
            else 0.0,
            "zero_result_rate": statistics.mean([not rankings[c["id"]] for c in cases]),
            "unanswerable_nonempty_rate": statistics.mean(
                [bool(rankings[c["id"]]) for c in unanswerable]
            )
            if unanswerable
            else 0.0,
        }
    )
    return result


def breakdowns(
    cases: list[dict[str, Any]], rankings: dict[str, list[str]], corpus: list[dict[str, Any]]
) -> dict[str, dict[str, dict[str, float | int]]]:
    sources = {item["id"]: item for item in corpus}
    dimensions: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for case in cases:
        dimensions["intent"][case["intent"]].append(case)
        dimensions["difficulty"][case["difficulty"]].append(case)
        dimensions["filtered"]["filtered" if case.get("filters") else "unfiltered"].append(case)
        if case["relevant"]:
            item = sources[case["relevant"][0]]
            for name, value in (
                ("source_type", item["source_type"]),
                ("role", item["role"]),
                ("method", item["method"]),
                ("kind", item["kind"]),
            ):
                dimensions[name][value].append(case)
    return {
        dimension: {name: metrics(group, rankings) for name, group in values.items()}
        for dimension, values in dimensions.items()
    }


def classify_failures(
    cases: list[dict[str, Any]],
    rankings: dict[str, list[str]],
    candidate_rankings: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    examples = []
    for case in cases:
        ranking, relevant = rankings[case["id"]], set(case["relevant"])
        first = next((i for i, item in enumerate(ranking, 1) if item in relevant), None)
        if not relevant:
            category = "unanswerable_returned_evidence" if ranking else "no_failure"
        elif first == 1:
            category = "no_failure"
        elif candidate_rankings is not None and not (
            set(candidate_rankings[case["id"]]) & relevant
        ):
            category = "relevant_candidate_lost_before_reranking"
        elif first is None:
            category = case["failure_annotation"]
        else:
            category = case["failure_annotation"]
        counts[category] += 1
        if category != "no_failure":
            examples.append(
                {
                    "case_id": case["id"],
                    "expected": case["relevant"],
                    "top_result": ranking[0] if ranking else None,
                    "first_relevant_rank": first,
                    "filter_decision": "applied" if case.get("filters") else "not_requested",
                    "category": category,
                    "reason": "deterministic provenance comparison",
                }
            )
    return {"counts": dict(counts), "examples": examples}


def paired_bootstrap(
    cases: list[dict[str, Any]],
    left: dict[str, list[str]],
    right: dict[str, list[str]],
    rounds: int = 2000,
) -> dict[str, float]:
    answerable = [case for case in cases if case["relevant"]]
    deltas = []
    randomizer = random.Random(20260904)
    for _ in range(rounds):
        sample = [randomizer.choice(answerable) for _ in answerable]
        deltas.append(float(metrics(sample, right)["mrr"]) - float(metrics(sample, left)["mrr"]))
    ordered = sorted(deltas)
    return {
        "mean_delta": statistics.mean(deltas),
        "ci95_low": ordered[int(rounds * 0.025)],
        "ci95_high": ordered[int(rounds * 0.975) - 1],
    }
