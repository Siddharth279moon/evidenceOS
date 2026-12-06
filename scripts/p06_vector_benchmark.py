from __future__ import annotations

import json
import re
import time
from pathlib import Path
from uuid import uuid4

import numpy as np
import psycopg
from pgvector.psycopg import register_vector

from evidenceos.config import get_settings


def main() -> None:
    table = f"p06_vector_benchmark_{uuid4().hex}"
    if not re.fullmatch(r"p06_vector_benchmark_[0-9a-f]{32}", table):
        raise RuntimeError("unsafe benchmark namespace")
    output: dict[str, object] = {}
    with psycopg.connect(get_settings().postgres_dsn.get_secret_value()) as connection:
        register_vector(connection)
        with connection.cursor() as cursor:
            try:
                cursor.execute(
                    f"CREATE UNLOGGED TABLE {table} "
                    "(id integer PRIMARY KEY, tenant_id integer NOT NULL, "
                    "embedding vector(768) NOT NULL)"
                )
                generator = np.random.default_rng(20260902)
                vectors = generator.normal(size=(3000, 768)).astype(np.float32)
                vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
                cursor.executemany(
                    f"INSERT INTO {table} (id, tenant_id, embedding) VALUES (%s, %s, %s)",
                    [
                        (index, 1 if index < 1500 else 2, vector)
                        for index, vector in enumerate(vectors)
                    ],
                )
                cursor.execute(
                    f"CREATE INDEX {table}_hnsw ON {table} USING hnsw "
                    "(embedding vector_cosine_ops) WITH (m=16, ef_construction=64)"
                )
                cursor.execute(f"ANALYZE {table}")
                query = vectors[42]
                cursor.execute("SET LOCAL enable_indexscan = off")
                cursor.execute("SET LOCAL enable_bitmapscan = off")
                started = time.perf_counter()
                cursor.execute(
                    f"SELECT id FROM {table} WHERE tenant_id = 1 "
                    "ORDER BY embedding <=> %s LIMIT 10",
                    (query,),
                )
                exact = [row[0] for row in cursor.fetchall()]
                exact_ms = (time.perf_counter() - started) * 1000
                cursor.execute("SET LOCAL enable_indexscan = on")
                cursor.execute("SET LOCAL enable_bitmapscan = on")
                cursor.execute("SET LOCAL hnsw.ef_search = 100")
                cursor.execute("SET LOCAL hnsw.iterative_scan = 'strict_order'")
                started = time.perf_counter()
                cursor.execute(
                    f"SELECT id FROM {table} WHERE tenant_id = 1 "
                    "ORDER BY embedding <=> %s LIMIT 10",
                    (query,),
                )
                hnsw = [row[0] for row in cursor.fetchall()]
                hnsw_ms = (time.perf_counter() - started) * 1000
                cursor.execute(
                    f"EXPLAIN (FORMAT TEXT) SELECT id FROM {table} WHERE tenant_id = 1 "
                    "ORDER BY embedding <=> %s LIMIT 10",
                    (query,),
                )
                plan = "\n".join(row[0] for row in cursor.fetchall())
                safe_plan = re.sub(r"'\[.*?\]'::vector", "'<query-vector>'::vector", plan)
                cursor.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
                version_row = cursor.fetchone()
                if version_row is None:
                    raise RuntimeError("pgvector extension unavailable")
                version = version_row[0]
                cursor.execute(
                    f"SELECT pg_total_relation_size('{table}'::regclass), "
                    f"pg_indexes_size('{table}'::regclass)"
                )
                size_row = cursor.fetchone()
                if size_row is None:
                    raise RuntimeError("benchmark size unavailable")
                relation_size, index_size = size_row
                output = {
                    "rows": 3000,
                    "tenant_rows": 1500,
                    "top_k": 10,
                    "exact_ids": exact,
                    "hnsw_ids": hnsw,
                    "hnsw_recall_at_10_vs_exact": len(set(exact) & set(hnsw)) / len(exact),
                    "exact_latency_ms": exact_ms,
                    "hnsw_latency_ms": hnsw_ms,
                    "ef_search": 100,
                    "iterative_scan": "strict_order",
                    "tenant_predicate_in_sql": True,
                    "pgvector_version": version,
                    "plan_uses_hnsw": "Index Scan" in plan and "hnsw" in plan,
                    "plan": safe_plan,
                    "relation_size_bytes": relation_size,
                    "index_size_bytes": index_size,
                }
            finally:
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
    path = Path("evaluation/p06/vector-results.json")
    path.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
