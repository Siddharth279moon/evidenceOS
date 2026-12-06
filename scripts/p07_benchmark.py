from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

import psycopg

from evidenceos.config import get_settings
from evidenceos.evaluation.p07 import (
    breakdowns,
    classify_failures,
    load_and_validate,
    metrics,
    paired_bootstrap,
)
from evidenceos.indexing.embeddings import BGEEmbeddingProvider
from evidenceos.reranking.provider import CrossEncoderReranker, RerankCandidate


def allowed(case: dict[str, Any], corpus: list[dict[str, Any]]) -> list[dict[str, Any]]:
    filters = case.get("filters", {})
    result = []
    for item in corpus:
        checks = [
            not filters.get("document_ids") or item["document_id"] in filters["document_ids"],
            not filters.get("document_version_ids")
            or item["version_id"] in filters["document_version_ids"],
            not filters.get("document_roles") or item["role"] in filters["document_roles"],
            not filters.get("page_numbers") or item.get("page") in filters["page_numbers"],
            not filters.get("extraction_methods")
            or item["method"] in filters["extraction_methods"],
            not filters.get("quality_states") or item["quality"] in filters["quality_states"],
            not filters.get("language") or item["language"] == filters["language"],
        ]
        page_range = filters.get("page_range")
        if page_range:
            checks.append(
                item.get("page") is not None
                and page_range["start"] <= item["page"] <= page_range["end"]
            )
        section = filters.get("section_path")
        if section:
            checks.append(item["section"][: len(section)] == section)
        if all(checks):
            result.append(item)
    if "expected_allowed" in case and [item["id"] for item in result] != case["expected_allowed"]:
        raise ValueError(f"filter fixture mismatch for {case['id']}")
    return result


def percentile(values: list[float], fraction: float) -> float:
    return sorted(values)[min(len(values) - 1, math.ceil(len(values) * fraction) - 1)]


def fuse(
    lexical: list[str],
    dense: list[str],
    *,
    k: int,
    lw: float,
    dw: float,
    depth: int,
    limit: int = 50,
) -> list[str]:
    lr = {item: rank for rank, item in enumerate(dict.fromkeys(lexical[:depth]), 1)}
    dr = {item: rank for rank, item in enumerate(dict.fromkeys(dense[:depth]), 1)}
    union = set(lr) | set(dr)
    return sorted(
        union,
        key=lambda item: (
            -(lw / (k + lr[item]) if item in lr else 0)
            - (dw / (k + dr[item]) if item in dr else 0),
            lr.get(item, 999),
            dr.get(item, 999),
            item,
        ),
    )[:limit]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=("tune", "heldout"), required=True)
    parser.add_argument("--model-path")
    parser.add_argument("--reranker-model-path")
    args = parser.parse_args()
    benchmark_path = Path("evaluation/p07/benchmark-v2.json")
    manifest_path = Path("evaluation/p07/manifest-v2.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    data = load_and_validate(benchmark_path, manifest["canonical_dataset_sha256"])
    split = "development" if args.stage == "tune" else "held_out"
    if split == "held_out" and not manifest.get("selected_rrf_parameters"):
        raise ValueError("RRF parameters must be frozen before held-out evaluation")
    cases = [case for case in data["cases"] if case["split"] == split]
    corpus = data["corpus"]
    embedding = BGEEmbeddingProvider(args.model_path)
    corpus_vectors = embedding.embed_documents([item["text"] for item in corpus])
    vector_by_id = {item["id"]: vector for item, vector in zip(corpus, corpus_vectors, strict=True)}
    lexical: dict[str, list[str]] = {}
    dense: dict[str, list[str]] = {}
    lexical_times: list[float] = []
    dense_times: list[float] = []
    with (
        psycopg.connect(get_settings().postgres_dsn.get_secret_value()) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "CREATE TEMP TABLE p07_lexical (id text PRIMARY KEY, body text NOT NULL, "
            "search tsvector NOT NULL) ON COMMIT DROP"
        )
        cursor.executemany(
            "INSERT INTO p07_lexical VALUES (%s,%s,to_tsvector('english',%s))",
            [(item["id"], item["text"], item["text"]) for item in corpus],
        )
        cursor.execute("CREATE INDEX p07_lexical_gin ON p07_lexical USING gin(search)")
        for case in cases:
            eligible = allowed(case, corpus)
            ids = [item["id"] for item in eligible]
            started = time.perf_counter()
            cursor.execute(
                "SELECT id FROM p07_lexical WHERE id=ANY(%s) AND search @@ "
                "websearch_to_tsquery('english',%s) ORDER BY ts_rank_cd(search,"
                "websearch_to_tsquery('english',%s),32) DESC,id LIMIT 50",
                (ids, case["query"], case["query"]),
            )
            lexical[case["id"]] = [row[0] for row in cursor.fetchall()]
            lexical_times.append((time.perf_counter() - started) * 1000)
            started = time.perf_counter()
            query_vector = embedding.embed_query(case["query"])
            dense[case["id"]] = [
                item["id"]
                for _, item in sorted(
                    (
                        (
                            sum(
                                a * b
                                for a, b in zip(query_vector, vector_by_id[item["id"]], strict=True)
                            ),
                            item,
                        )
                        for item in eligible
                    ),
                    key=lambda pair: (-pair[0], pair[1]["id"]),
                )[:50]
            ]
            dense_times.append((time.perf_counter() - started) * 1000)
    if args.stage == "tune":
        records = []
        for k in manifest["rrf_search_space"]["rank_constant"]:
            for lw in manifest["rrf_search_space"]["lexical_weight"]:
                for dw in manifest["rrf_search_space"]["dense_weight"]:
                    for depth in manifest["rrf_search_space"]["candidate_depth"]:
                        ranks = {
                            case["id"]: fuse(
                                lexical[case["id"]],
                                dense[case["id"]],
                                k=k,
                                lw=lw,
                                dw=dw,
                                depth=depth,
                            )
                            for case in cases
                        }
                        score = metrics(cases, ranks)
                        records.append(
                            {
                                "rank_constant": k,
                                "lexical_weight": lw,
                                "dense_weight": dw,
                                "candidate_depth": depth,
                                **score,
                            }
                        )
        winner = max(
            records,
            key=lambda row: (
                row["mrr"],
                row["recall_at_3"],
                -row["candidate_depth"],
                -abs(row["rank_constant"] - 60),
                -abs(row["lexical_weight"] - 1),
                -abs(row["dense_weight"] - 1),
            ),
        )
        selected = {
            key: winner[key]
            for key in ("rank_constant", "lexical_weight", "dense_weight", "candidate_depth")
        }
        output = {
            "split": split,
            "grid_size": len(records),
            "records": records,
            "selected": selected,
            "lexical": metrics(cases, lexical),
            "dense": metrics(cases, dense),
        }
        manifest["selected_rrf_parameters"] = selected
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        target = Path("evaluation/p07/tuning-results.json")
    else:
        selected = manifest["selected_rrf_parameters"]
        fused: dict[str, list[str]] = {}
        fusion_times: list[float] = []
        for case in cases:
            fusion_started = time.perf_counter()
            fused[case["id"]] = fuse(
                lexical[case["id"]],
                dense[case["id"]],
                k=selected["rank_constant"],
                lw=selected["lexical_weight"],
                dw=selected["dense_weight"],
                depth=selected["candidate_depth"],
            )
            fusion_times.append((time.perf_counter() - fusion_started) * 1000)
        startup_started = time.perf_counter()
        reranker = CrossEncoderReranker(args.reranker_model_path)
        startup_seconds = time.perf_counter() - startup_started
        reranked: dict[str, list[str]] = {}
        rerank_times = []
        corpus_by_id = {item["id"]: item for item in corpus}
        for case in cases:
            candidate_ids = fused[case["id"]][:20]
            candidates = [
                RerankCandidate(
                    __import__("uuid").uuid5(__import__("uuid").NAMESPACE_URL, item),
                    " / ".join(corpus_by_id[item]["section"]),
                    corpus_by_id[item]["text"],
                )
                for item in candidate_ids
            ]
            started = time.perf_counter()
            scores = reranker.score(case["query"], candidates)
            rerank_times.append((time.perf_counter() - started) * 1000)
            by_uuid = {score.chunk_id: score.score for score in scores}
            reranked[case["id"]] = [
                item
                for _, item in sorted(
                    (
                        (by_uuid[candidate.chunk_id], item)
                        for candidate, item in zip(candidates, candidate_ids, strict=True)
                    ),
                    key=lambda pair: (-pair[0], pair[1]),
                )
            ]
        configs = {"lexical": lexical, "dense": dense, "fused": fused, "fused_reranked": reranked}
        results: dict[str, dict[str, Any]] = {
            name: {
                **metrics(cases, ranks),
                "breakdowns": breakdowns(cases, ranks, corpus),
                "failures": classify_failures(
                    cases, ranks, fused if name == "fused_reranked" else None
                ),
            }
            for name, ranks in configs.items()
        }
        improved = sum(
            1
            for c in cases
            if reranked[c["id"]][:1]
            and reranked[c["id"]][0] in c["relevant"]
            and not (fused[c["id"]][:1] and fused[c["id"]][0] in c["relevant"])
        )
        degraded = sum(
            1
            for c in cases
            if fused[c["id"]][:1]
            and fused[c["id"]][0] in c["relevant"]
            and not (reranked[c["id"]][:1] and reranked[c["id"]][0] in c["relevant"])
        )
        improved_ids = [
            case["id"]
            for case in cases
            if reranked[case["id"]][:1]
            and reranked[case["id"]][0] in case["relevant"]
            and not (fused[case["id"]][:1] and fused[case["id"]][0] in case["relevant"])
        ]
        degraded_ids = [
            case["id"]
            for case in cases
            if fused[case["id"]][:1]
            and fused[case["id"]][0] in case["relevant"]
            and not (reranked[case["id"]][:1] and reranked[case["id"]][0] in case["relevant"])
        ]
        case_details: list[dict[str, Any]] = []
        for case in cases:
            relevant = set(case["relevant"])
            component_ranks = {
                name: next(
                    (rank for rank, item in enumerate(ranking[case["id"]], 1) if item in relevant),
                    None,
                )
                for name, ranking in configs.items()
            }
            case_details.append(
                {
                    "case_id": case["id"],
                    "expected": case["relevant"],
                    "component_first_relevant_ranks": component_ranks,
                    "eligible_count": len(allowed(case, corpus)),
                    "filter_applied": bool(case.get("filters")),
                }
            )
        ranks_by_case = {
            item["case_id"]: item["component_first_relevant_ranks"] for item in case_details
        }
        for result in results.values():
            for example in result["failures"]["examples"]:
                example["component_first_relevant_ranks"] = ranks_by_case[example["case_id"]]
        reranker_candidates = sum(min(len(fused[case["id"]]), 20) for case in cases)
        reranker_seconds = sum(rerank_times) / 1000
        fused_end_to_end = [
            lexical_ms + dense_ms + fusion_ms
            for lexical_ms, dense_ms, fusion_ms in zip(
                lexical_times, dense_times, fusion_times, strict=True
            )
        ]
        reranked_end_to_end = [
            fused_ms + rerank_ms
            for fused_ms, rerank_ms in zip(fused_end_to_end, rerank_times, strict=True)
        ]
        output = {
            "split": split,
            "same_cases": True,
            "dense_mode": "exact",
            "selected_rrf": selected,
            "results": results,
            "paired_bootstrap_fused_to_reranked": paired_bootstrap(cases, fused, reranked),
            "reranker": {
                "description": reranker.describe().__dict__,
                "improved": improved,
                "degraded": degraded,
                "improved_case_ids": improved_ids,
                "degraded_case_ids": degraded_ids,
                "candidate_recall": sum(
                    bool(set(fused[case["id"]][:20]) & set(case["relevant"]))
                    for case in cases
                    if case["relevant"]
                )
                / sum(bool(case["relevant"]) for case in cases),
                "candidate_count_total": reranker_candidates,
                "throughput_candidates_per_second": reranker_candidates / reranker_seconds,
                "startup_seconds": startup_seconds,
                "fallback_rate": 0.0,
                "latency_ms_p50": statistics.median(rerank_times),
                "latency_ms_p95": percentile(rerank_times, 0.95),
            },
            "component_latency_ms": {
                "lexical_p50": statistics.median(lexical_times),
                "lexical_p95": percentile(lexical_times, 0.95),
                "dense_p50": statistics.median(dense_times),
                "dense_p95": percentile(dense_times, 0.95),
                "fusion_p50": statistics.median(fusion_times),
                "fusion_p95": percentile(fusion_times, 0.95),
            },
            "end_to_end_latency_ms": {
                "lexical_p50": statistics.median(lexical_times),
                "lexical_p95": percentile(lexical_times, 0.95),
                "dense_p50": statistics.median(dense_times),
                "dense_p95": percentile(dense_times, 0.95),
                "fused_p50": statistics.median(fused_end_to_end),
                "fused_p95": percentile(fused_end_to_end, 0.95),
                "fused_reranked_p50": statistics.median(reranked_end_to_end),
                "fused_reranked_p95": percentile(reranked_end_to_end, 0.95),
            },
            "candidate_counts": {
                name: statistics.mean(len(ranking[case["id"]]) for case in cases)
                for name, ranking in configs.items()
            },
            "mean_filter_selectivity": statistics.mean(
                len(allowed(case, corpus)) / len(corpus) for case in cases
            ),
            "case_details": case_details,
        }
        manifest["held_out_examined"] = True
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        target = Path("evaluation/p07/heldout-results.json")
    target.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {"output": str(target), "summary": output.get("selected", output.get("results"))},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
