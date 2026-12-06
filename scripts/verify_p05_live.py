from __future__ import annotations

import time
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "p05"
BASE_URL = "http://127.0.0.1:8000"


def wait_for_job(client: httpx.Client, headers: dict[str, str], job_id: str) -> str:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        response = client.get(f"/ingestion-jobs/{job_id}", headers=headers)
        response.raise_for_status()
        status = str(response.json()["status"])
        if status in {"ready", "needs_review", "failed", "cancelled"}:
            return status
        time.sleep(0.5)
    raise TimeoutError(f"job {job_id} did not finish")


def main() -> None:
    marker = uuid4().hex[:12]
    with httpx.Client(base_url=BASE_URL, timeout=30) as client:
        email = f"p05-live-{marker}@example.com"
        password = "p05 live verification password"
        register = client.post(
            "/auth/register",
            json={"email": email, "display_name": "P05 verifier", "password": password},
        )
        register.raise_for_status()
        token_response = client.post("/auth/token", data={"username": email, "password": password})
        token_response.raise_for_status()
        headers = {"Authorization": f"Bearer {token_response.json()['access_token']}"}
        organization = client.post(
            "/organizations",
            headers=headers,
            json={"name": f"P05 Live {marker}", "slug": f"p05-live-{marker}"},
        )
        organization.raise_for_status()
        project = client.post(
            f"/organizations/{organization.json()['id']}/projects",
            headers=headers,
            json={"name": "P05 extraction", "slug": "extraction"},
        )
        project.raise_for_status()
        project_id = project.json()["id"]
        cases = [
            ("native-text-table.pdf", "application/pdf"),
            ("scanned.pdf", "application/pdf"),
            (
                "lists-and-table.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
        ]
        results: list[str] = []
        for index, (name, media_type) in enumerate(cases):
            upload_headers = {**headers, "Idempotency-Key": f"p05-live-{marker}-{index}"}
            with (FIXTURES / name).open("rb") as stream:
                response = client.post(
                    f"/projects/{project_id}/documents",
                    headers=upload_headers,
                    data={"title": name, "role": "project_specification"},
                    files={"file": (name, stream, media_type)},
                )
            response.raise_for_status()
            payload = response.json()
            status = wait_for_job(client, headers, payload["ingestion_job"]["id"])
            if status not in {"ready", "needs_review"}:
                raise RuntimeError(f"{name} ended as {status}")
            version_id = payload["version"]["id"]
            report = client.get(
                f"/document-versions/{version_id}/extraction-report", headers=headers
            )
            report.raise_for_status()
            if name.endswith(".pdf"):
                pages = client.get(f"/document-versions/{version_id}/pages", headers=headers)
                pages.raise_for_status()
                if len(pages.json()) != 1:
                    raise RuntimeError(f"{name} did not retain one page")
            else:
                blocks = client.get(f"/document-versions/{version_id}/blocks", headers=headers)
                tables = client.get(f"/document-versions/{version_id}/tables", headers=headers)
                blocks.raise_for_status()
                tables.raise_for_status()
                if not blocks.json() or not tables.json():
                    raise RuntimeError("DOCX evidence structure is missing")
            if name == "scanned.pdf" and report.json()["ocr_pages"] != 1:
                raise RuntimeError("scanned PDF did not use OCR")
            results.append(f"{name}:{status}")
        print("P05 live workflows passed: " + ", ".join(results))


if __name__ == "__main__":
    main()
