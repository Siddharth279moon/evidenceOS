"""Bounded local synthetic ingestion and authenticated lexical query load probe."""

from __future__ import annotations

import argparse
import io
import json
import os
import platform
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from docx import Document as DocxDocument
from sqlalchemy import create_engine, text

from evidenceos.config import get_settings
from evidenceos.persistence.session import psycopg_url


@dataclass(frozen=True)
class Bounds:
    samples_per_level: int = 8
    max_concurrency: int = 3
    uploads: int = 2
    warmup: int = 2
    deadline_seconds: int = 120

    def validate(self) -> None:
        if not 4 <= self.samples_per_level <= 30:
            raise ValueError("samples_per_level must be 4..30")
        if not 1 <= self.max_concurrency <= 4:
            raise ValueError("max_concurrency must be 1..4")
        if not 1 <= self.uploads <= 3 or not 0 <= self.warmup <= 5:
            raise ValueError("uploads or warmup exceeds local bound")
        if not 30 <= self.deadline_seconds <= 180:
            raise ValueError("deadline_seconds must be 30..180")


def percentile(values: list[float], rank: float) -> float:
    ordered = sorted(values)
    index = (len(ordered) - 1) * rank
    lower = int(index)
    return ordered[lower] + (ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower]) * (
        index - lower
    )


def _document(number: int) -> bytes:
    document = DocxDocument()
    document.add_heading("Synthetic pump specification", 0)
    for index in range(12):
        document.add_paragraph(
            f"Inspection section {index + 1}. Pump pressure must be {10 + number} bar "
            "during the synthetic acceptance test. Record the measured pressure."
        )
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _api(client: httpx.Client, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    response = client.request(method, path, **kwargs)
    response.raise_for_status()
    result = response.json()
    assert isinstance(result, dict)
    return result


def _database_sizes(project_id: str) -> dict[str, int]:
    settings = get_settings()
    engine = create_engine(psycopg_url(settings.postgres_dsn.get_secret_value()))
    try:
        with engine.connect() as connection:
            chunk_count = connection.scalar(
                text("SELECT count(*) FROM chunks WHERE project_id = :project"),
                {"project": project_id},
            )
            vector_bytes = connection.scalar(
                text(
                    "SELECT coalesce(sum(pg_column_size(embedding)),0) "
                    "FROM chunks WHERE project_id = :project AND embedding IS NOT NULL"
                ),
                {"project": project_id},
            )
            table_bytes = connection.scalar(text("SELECT pg_total_relation_size('chunks')"))
        return {
            "project_chunks": int(chunk_count or 0),
            "project_vector_bytes": int(vector_bytes or 0),
            "global_chunks_relation_bytes": int(table_bytes or 0),
        }
    finally:
        engine.dispose()


def _queue(client: httpx.Client) -> float | None:
    try:
        response = client.get(
            "http://127.0.0.1:9090/api/v1/query",
            params={"query": 'evidenceos_queue_depth{queue="ingestion"}'},
            timeout=2,
        )
        values = response.json()["data"]["result"]
        return float(values[0]["value"][1]) if values else None
    except (httpx.HTTPError, KeyError, ValueError, IndexError):
        return None


def run(base_url: str, bounds: Bounds) -> dict[str, object]:
    bounds.validate()
    identity = uuid4().hex[:12]
    password = "synthetic p12 local password only"
    started = time.perf_counter()
    queue_samples: list[float] = []
    with httpx.Client(base_url=base_url, timeout=12) as client:
        _api(
            client,
            "POST",
            "/auth/register",
            json={
                "email": f"p12-{identity}@example.com",
                "display_name": "P12 synthetic",
                "password": password,
            },
        )
        token = _api(
            client,
            "POST",
            "/auth/token",
            data={"username": f"p12-{identity}@example.com", "password": password},
        )["access_token"]
        client.headers.update({"Authorization": f"Bearer {token}"})
        organization = _api(
            client,
            "POST",
            "/organizations",
            json={"name": "P12 synthetic", "slug": f"p12-{identity}"},
        )
        project = _api(
            client,
            "POST",
            f"/organizations/{organization['id']}/projects",
            json={"name": "P12 bounded load", "slug": f"load-{identity}"},
        )
        project_id = str(project["id"])
        versions: list[str] = []
        jobs: list[str] = []
        try:
            before = _database_sizes(project_id)
            upload_started = time.perf_counter()
            for number in range(bounds.uploads):
                uploaded = _api(
                    client,
                    "POST",
                    f"/projects/{project_id}/documents",
                    headers={"Idempotency-Key": f"p12-{identity}-{number}"},
                    data={
                        "title": f"Synthetic specification {number}",
                        "role": "project_specification",
                    },
                    files={
                        "file": (
                            f"spec-{number}.docx",
                            _document(number),
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        )
                    },
                )
                versions.append(str(uploaded["version"]["id"]))
                jobs.append(str(uploaded["ingestion_job"]["id"]))
            deadline = time.monotonic() + bounds.deadline_seconds
            states: dict[str, str] = {}
            while time.monotonic() < deadline:
                states = {
                    job: str(_api(client, "GET", f"/ingestion-jobs/{job}")["status"])
                    for job in jobs
                }
                depth = _queue(client)
                if depth is not None:
                    queue_samples.append(depth)
                if all(value in {"ready", "needs_review", "failed"} for value in states.values()):
                    break
                time.sleep(1)
            ingestion_elapsed = time.perf_counter() - upload_started
            if not all(value in {"ready", "needs_review"} for value in states.values()):
                raise RuntimeError(f"synthetic ingestion did not finish safely: {states}")
            index_states: dict[str, str] = {}
            while time.monotonic() < deadline:
                for version in versions:
                    response = client.get(f"/document-versions/{version}/indexing-status")
                    if response.status_code == 200:
                        index_states[version] = str(response.json()["status"])
                if all(index_states.get(version) == "ready" for version in versions):
                    break
                time.sleep(1)
            if not all(index_states.get(version) == "ready" for version in versions):
                raise RuntimeError(
                    f"synthetic indexing did not finish within bound: {index_states}"
                )
            after = _database_sizes(project_id)
            query_path = f"/projects/{project_id}/retrieval/lexical"
            payload = {"query": "pump pressure acceptance test", "top_k": 3}
            for _ in range(bounds.warmup):
                _api(client, "POST", query_path, json=payload)

            def query(_: int) -> tuple[float, int]:
                with httpx.Client(
                    base_url=base_url, timeout=12, headers={"Authorization": f"Bearer {token}"}
                ) as caller:
                    began = time.perf_counter()
                    try:
                        response = caller.post(query_path, json=payload)
                        return time.perf_counter() - began, response.status_code
                    except httpx.TimeoutException:
                        return time.perf_counter() - began, 0

            levels: list[dict[str, object]] = []
            for concurrency in sorted({1, bounds.max_concurrency}):
                level_started = time.perf_counter()
                with ThreadPoolExecutor(max_workers=concurrency) as executor:
                    samples = list(executor.map(query, range(bounds.samples_per_level)))
                elapsed = time.perf_counter() - level_started
                durations = [sample[0] for sample in samples]
                errors = sum(code != 200 for _, code in samples)
                levels.append(
                    {
                        "concurrency": concurrency,
                        "samples": len(samples),
                        "p50_seconds": round(percentile(durations, 0.5), 4),
                        "p95_seconds": round(percentile(durations, 0.95), 4),
                        "throughput_per_second": round(len(samples) / elapsed, 3),
                        "error_count": errors,
                        "timeout_count": sum(code == 0 for _, code in samples),
                    }
                )
            return {
                "status": "local_synthetic_measurement",
                "recorded_at": datetime.now(UTC).isoformat(),
                "environment": {
                    "platform": platform.platform(),
                    "logical_cpus": os.cpu_count(),
                    "python": platform.python_version(),
                    "api": base_url,
                },
                "configuration": {
                    "query": "authenticated lexical, top_k=3",
                    "provider": "none",
                    "warmup": bounds.warmup,
                    "uploads": bounds.uploads,
                    "samples_per_level": bounds.samples_per_level,
                    "max_concurrency": bounds.max_concurrency,
                    "deadline_seconds": bounds.deadline_seconds,
                },
                "ingestion": {
                    "completed": len(jobs),
                    "elapsed_seconds": round(ingestion_elapsed, 3),
                    "throughput_per_second": round(len(jobs) / ingestion_elapsed, 3),
                    "maximum_scraped_queue_depth": max(queue_samples) if queue_samples else None,
                },
                "database": {"before": before, "after": after},
                "queries": levels,
                "elapsed_total_seconds": round(time.perf_counter() - started, 3),
            }
        finally:
            client.delete(f"/projects/{project_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--samples-per-level", type=int, default=8)
    parser.add_argument("--max-concurrency", type=int, default=3)
    parser.add_argument("--uploads", type=int, default=2)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--deadline-seconds", type=int, default=120)
    parser.add_argument("--output", type=Path, default=Path("evaluation/p12-load.json"))
    args = parser.parse_args()
    result = run(
        args.api,
        Bounds(
            args.samples_per_level,
            args.max_concurrency,
            args.uploads,
            args.warmup,
            args.deadline_seconds,
        ),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
