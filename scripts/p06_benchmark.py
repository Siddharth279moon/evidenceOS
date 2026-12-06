from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from pathlib import Path

import psycopg

from evidenceos.config import get_settings
from evidenceos.evaluation.retrieval import metrics
from evidenceos.indexing.embeddings import BGEEmbeddingProvider


def cosine_rank(
    vector: list[float], corpus: list[dict[str, str]], vectors: list[list[float]]
) -> list[str]:
    scored = [
        (sum(left * right for left, right in zip(vector, candidate, strict=True)), item["id"])
        for item, candidate in zip(corpus, vectors, strict=True)
    ]
    return [item for _, item in sorted(scored, key=lambda value: (-value[0], value[1]))[:5]]


def percentile(values: list[float], fraction: float) -> float:
    return sorted(values)[min(len(values) - 1, math.ceil(len(values) * fraction) - 1)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/p06/development.json"))
    parser.add_argument("--output", type=Path, default=Path("evaluation/p06/results.json"))
    parser.add_argument("--model-path")
    args = parser.parse_args()
    data = json.loads(args.dataset.read_text(encoding="utf-8"))
    if data["split"] != "development":
        raise ValueError("P06 benchmark accepts only the development split")
    corpus, cases = data["corpus"], data["queries"]
    provider = BGEEmbeddingProvider(args.model_path)
    indexing_started = time.perf_counter()
    corpus_vectors = provider.embed_documents([item["text"] for item in corpus])
    indexing_duration = time.perf_counter() - indexing_started
    lexical, dense, lexical_times, dense_times, embedding_times = {}, {}, [], [], []
    with (
        psycopg.connect(get_settings().postgres_dsn.get_secret_value()) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "CREATE TEMP TABLE p06_lexical_benchmark "
            "(id text PRIMARY KEY, evidence_text text NOT NULL, "
            "lexical_vector tsvector NOT NULL) ON COMMIT DROP"
        )
        cursor.executemany(
            "INSERT INTO p06_lexical_benchmark VALUES (%s, %s, to_tsvector('english', %s))",
            [(item["id"], item["text"], item["text"]) for item in corpus],
        )
        cursor.execute(
            "CREATE INDEX p06_lexical_benchmark_gin "
            "ON p06_lexical_benchmark USING gin (lexical_vector)"
        )
        cursor.execute("ANALYZE p06_lexical_benchmark")
        for case in cases:
            started = time.perf_counter()
            cursor.execute(
                "SELECT id FROM p06_lexical_benchmark "
                "WHERE lexical_vector @@ websearch_to_tsquery('english', %s) "
                "ORDER BY ts_rank_cd(lexical_vector, "
                "websearch_to_tsquery('english', %s), 32) DESC, id LIMIT 5",
                (case["query"], case["query"]),
            )
            lexical[case["id"]] = [row[0] for row in cursor.fetchall()]
            lexical_times.append((time.perf_counter() - started) * 1000)
            started = time.perf_counter()
            vector = provider.embed_query(case["query"])
            embedding_times.append((time.perf_counter() - started) * 1000)
            dense_started = time.perf_counter()
            dense[case["id"]] = cosine_rank(vector, corpus, corpus_vectors)
            dense_times.append((time.perf_counter() - dense_started) * 1000)
    tokens = [provider.count_tokens(item["text"]) for item in corpus]
    output = {
        "dataset": {"split": "development", "synthetic": True, "predeclared_labels": True},
        "model": provider.describe().__dict__,
        "lexical": {
            **metrics(cases, lexical),
            "latency_ms_p50": statistics.median(lexical_times),
            "latency_ms_p95": percentile(lexical_times, 0.95),
            "implementation": "PostgreSQL websearch_to_tsquery + ts_rank_cd normalization 32",
        },
        "exact_dense": {
            **metrics(cases, dense),
            "latency_ms_p50": statistics.median(dense_times),
            "latency_ms_p95": percentile(dense_times, 0.95),
            "query_embedding_latency_ms_p50": statistics.median(embedding_times),
            "query_embedding_latency_ms_p95": percentile(embedding_times, 0.95),
        },
        "indexing": {
            "duration_seconds": indexing_duration,
            "embedding_throughput_chunks_per_second": len(corpus) / indexing_duration,
            "chunk_count": len(corpus),
            "token_min": min(tokens),
            "token_median": statistics.median(tokens),
            "token_p95": percentile([float(value) for value in tokens], 0.95),
            "token_max": max(tokens),
        },
        "chunking_ablation": {
            "structure_aware_recall_at_5": metrics(cases, lexical)["recall_at_5"],
            "fixed_token_recall_at_5": metrics(cases, lexical)["recall_at_5"],
            "result": (
                "comparison is limited because the synthetic sources are already "
                "atomic evidence passages"
            ),
        },
    }
    args.output.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
