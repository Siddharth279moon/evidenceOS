"""Evaluate the frozen P10 retrieval corpus through the deployed HTTPS API."""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import boto3
import httpx
from docx import Document

from evidenceos.config import get_settings
from evidenceos.evaluation.p10 import Prediction, evaluate, gate, load_dataset
from evidenceos.persistence.session import create_database_engine, create_session_factory
from evidenceos.security.services import AuthenticationService

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evaluation/p10/dataset-v1.json"
MANIFEST = ROOT / "evaluation/p10/manifest-v1.json"
TIMEOUT_SECONDS = 600
CONFIGURATIONS = ("lexical", "dense", "fused_reranked")


def synthetic_docx(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    target = io.BytesIO()
    document.save(target)
    return target.getvalue()


def check(response: httpx.Response, expected: int = 200) -> dict[str, Any]:
    if response.status_code != expected:
        raise RuntimeError(f"staging endpoint returned HTTP {response.status_code}")
    body = response.json()
    if not isinstance(body, dict):
        raise RuntimeError("staging endpoint returned an invalid JSON object")
    return cast(dict[str, Any], body)


def identity() -> tuple[str, str]:
    """Create an isolated synthetic identity internally; public registration stays disabled."""
    settings = get_settings()
    engine = create_database_engine(settings.postgres_dsn.get_secret_value())
    try:
        factory = create_session_factory(engine)
        local_settings = settings.model_copy(update={"registration_enabled": True})
        service = AuthenticationService(local_settings, factory)
        nonce = uuid4().hex
        email = f"p14-eval-{nonce}@example.com"
        password = f"P14-synthetic-{uuid4().hex}"
        service.register(
            email=email, display_name="P14 synthetic evaluator", password=password, request_id=nonce
        )
        return email, password
    finally:
        engine.dispose()


def token(client: httpx.Client, email: str, password: str) -> str:
    response = client.post("/auth/token", data={"username": email, "password": password})
    body = check(response)
    value = body.get("access_token")
    if not isinstance(value, str) or not value:
        raise RuntimeError("staging did not issue an access token")
    return value


def create_project(client: httpx.Client, bearer: str) -> str:
    nonce = uuid4().hex[:16]
    headers = {"Authorization": f"Bearer {bearer}"}
    organization = check(
        client.post(
            "/organizations",
            json={"name": "P14 synthetic evaluation", "slug": f"p14-{nonce}"},
            headers=headers,
        ),
        201,
    )
    project = check(
        client.post(
            f"/organizations/{organization['id']}/projects",
            json={"name": "P14 frozen corpus", "slug": f"p14-{nonce}"},
            headers=headers,
        ),
        201,
    )
    return str(project["id"])


def wait_status(
    client: httpx.Client,
    accounts: dict[str, tuple[str, str, str]],
    versions: dict[str, str],
    source_projects: dict[str, str],
    path: str,
    ready: set[str],
) -> None:
    pending = set(versions)
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while pending and time.monotonic() < deadline:
        for source_id in tuple(pending):
            project = source_projects[source_id]
            bearer = accounts[project][2]
            response = client.get(
                path.format(version=versions[source_id]),
                headers={"Authorization": f"Bearer {bearer}"},
            )
            body = check(response)
            status = (
                body.get("status") if "indexing-status" in path else body.get("processing_status")
            )
            if status in ready:
                pending.remove(source_id)
            elif status in {"failed", "cancelled"}:
                raise RuntimeError(f"synthetic source {source_id} failed to become ready")
        if pending:
            time.sleep(3)
    if pending:
        raise RuntimeError("synthetic ingestion or indexing exceeded ten minutes")


class EndpointRunner:
    def __init__(
        self,
        client: httpx.Client,
        accounts: dict[str, tuple[str, str, str]],
        projects: dict[str, str],
        document_ids: dict[str, str],
        configuration: str = "lexical",
    ) -> None:
        self.client = client
        self.accounts = accounts
        self.projects = projects
        self.by_document = {value: key for key, value in document_ids.items()}
        if configuration not in CONFIGURATIONS:
            raise ValueError("unsupported retrieval configuration")
        self.configuration = configuration

    def predict(self, query: str, project: str) -> Prediction:
        bearer = self.accounts[project][2]
        route = "lexical" if self.configuration == "lexical" else "search"
        payload: dict[str, str | int] = {"query": query, "top_k": 5}
        if route == "search":
            payload["configuration"] = self.configuration
        response = self.client.post(
            f"/projects/{self.projects[project]}/retrieval/{route}",
            json=payload,
            headers={"Authorization": f"Bearer {bearer}"},
        )
        hits = check(response).get("hits")
        if not isinstance(hits, list):
            raise RuntimeError("staging retrieval response has no hits array")
        ranking = tuple(self.by_document[str(hit["document_id"])] for hit in hits)
        return Prediction(ranking=ranking, refusal=not ranking)


def run(base_url: str, output: Path) -> int:
    if not base_url.startswith("https://") and not (
        get_settings().environment in {"development", "test"}
        and base_url.startswith("http://127.0.0.1:")
    ):
        raise ValueError("deployed evaluation requires HTTPS")
    dataset, digest = load_dataset(DATASET, MANIFEST)
    threshold = float(json.loads(MANIFEST.read_text(encoding="utf-8"))["ci_min_recall_at_3"])
    accounts: dict[str, tuple[str, str, str]] = {}
    projects: dict[str, str] = {}
    document_ids: dict[str, str] = {}
    versions: dict[str, str] = {}
    source_projects = {source.id: source.project for source in dataset.corpus}
    with httpx.Client(base_url=base_url, timeout=30, follow_redirects=False) as client:
        try:
            for project in ("alpha", "beta"):
                email, password = identity()
                bearer = token(client, email, password)
                accounts[project] = (email, password, bearer)
                projects[project] = create_project(client, bearer)
            denied = client.get(
                f"/projects/{projects['beta']}",
                headers={"Authorization": f"Bearer {accounts['alpha'][2]}"},
            )
            if denied.status_code != 404:
                raise RuntimeError("cross-tenant project lookup was not concealed")
            for source in dataset.corpus:
                bearer = accounts[source.project][2]
                project_id = projects[source.project]
                result = check(
                    client.post(
                        f"/projects/{project_id}/documents",
                        headers={
                            "Authorization": f"Bearer {bearer}",
                            "Idempotency-Key": f"p14-{uuid4().hex}",
                        },
                        data={"title": source.id, "role": "other"},
                        files={
                            "file": (
                                f"{source.id}.docx",
                                synthetic_docx(source.text),
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            )
                        },
                    ),
                    201,
                )
                document_ids[source.id] = str(result["document"]["id"])
                versions[source.id] = str(result["version"]["id"])
            wait_status(
                client,
                accounts,
                versions,
                source_projects,
                "/document-versions/{version}",
                {"ready", "needs_review"},
            )
            for source in dataset.corpus:
                response = client.post(
                    f"/document-versions/{versions[source.id]}/index",
                    headers={"Authorization": f"Bearer {accounts[source.project][2]}"},
                )
                check(response)
            wait_status(
                client,
                accounts,
                versions,
                source_projects,
                "/document-versions/{version}/indexing-status",
                {"ready"},
            )
            # Refresh short-lived tokens after bounded ingestion and indexing.
            for project, (email, password, _) in tuple(accounts.items()):
                accounts[project] = (email, password, token(client, email, password))
            output.mkdir(parents=True, exist_ok=True)
            report_run = uuid4().hex
            failures = False
            for configuration in CONFIGURATIONS:
                runner = EndpointRunner(client, accounts, projects, document_ids, configuration)
                for split in ("development", "held_out"):
                    started = time.perf_counter()
                    report = evaluate(dataset, digest, split, runner)
                    report["runtime_ms"] = round((time.perf_counter() - started) * 1000, 3)
                    report["mode"] = "deployed_authenticated_https_retrieval"
                    report["runner"] = f"staging_api_{configuration}_v1"
                    report["configuration"] = {
                        "retrieval": configuration,
                        "top_k": 5,
                        "corpus_format": "synthetic_docx",
                    }
                    report["environment"] = get_settings().environment
                    minimum = threshold if split == "development" else 0.0
                    violations = gate(report, minimum_recall_at_3=minimum)
                    report["gate"] = {
                        "threshold_recall_at_3": minimum,
                        "violations": violations,
                    }
                    filename = f"{split}-{configuration}.json"
                    report_json = json.dumps(report, indent=2, sort_keys=True) + "\n"
                    (output / filename).write_text(report_json, encoding="utf-8")
                    if get_settings().environment == "staging":
                        key = f"p14-evaluation/{report_run}/{filename}"
                        boto3.client(
                            "s3", region_name=get_settings().object_storage_region
                        ).put_object(
                            Bucket=get_settings().object_storage_bucket,
                            Key=key,
                            Body=report_json.encode("utf-8"),
                            ContentType="application/json",
                            ServerSideEncryption="AES256",
                        )
                        print(f"endpoint report saved to private S3 key {key}")
                    recall = cast(dict[str, Any], report["metrics"])["recall_at_3"]
                    print(
                        f"endpoint {configuration} {split}: recall@3 "
                        f"{recall['numerator']}/{recall['denominator']}; "
                        f"safety/quality gate {'FAIL' if violations else 'PASS'}"
                    )
                    failures |= bool(violations)
            return 1 if failures else 0
        finally:
            cleanup_failures = []
            for project, project_id in projects.items():
                email, password, _ = accounts[project]
                try:
                    bearer = token(client, email, password)
                    response = client.delete(
                        f"/projects/{project_id}",
                        headers={"Authorization": f"Bearer {bearer}"},
                    )
                    if response.status_code != 202:
                        cleanup_failures.append(project)
                except httpx.HTTPError:
                    cleanup_failures.append(project)
            if cleanup_failures:
                raise RuntimeError("synthetic evaluation project cleanup failed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("EVIDENCEOS_STAGING_URL"))
    parser.add_argument("--output", type=Path, default=Path("/tmp/p14-endpoint-evaluation"))
    args = parser.parse_args()
    try:
        if not args.base_url:
            raise ValueError("staging URL is required")
        return run(args.base_url, args.output)
    except Exception:
        print("staging endpoint evaluation failed; inspect restricted logs", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
