"""Prepare and clean up a disposable, loopback-only synthetic UI demo."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = ROOT / ".local-demo"
SESSION = DEMO_DIR / "session.json"
TITLE = "Synthetic pressure specification"
TIMEOUT_SECONDS = 120


def checked(response: httpx.Response, expected: int) -> dict[str, Any]:
    if response.status_code != expected:
        raise RuntimeError(f"local demo API returned HTTP {response.status_code}")
    body = response.json()
    if not isinstance(body, dict):
        raise RuntimeError("local demo API returned invalid JSON")
    return cast(dict[str, Any], body)


def bearer(client: httpx.Client, email: str, password: str) -> str:
    result = checked(
        client.post("/auth/token", data={"username": email, "password": password}), 200
    )
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("local demo sign-in failed")
    return token


def request(
    client: httpx.Client,
    method: str,
    path: str,
    token: str,
    expected: int,
    **kwargs: Any,
) -> dict[str, Any]:
    headers = dict(kwargs.pop("headers", {}))
    headers["Authorization"] = f"Bearer {token}"
    return checked(client.request(method, path, headers=headers, **kwargs), expected)


def make_pdf(path: Path, pressure: int) -> None:
    document = canvas.Canvas(str(path), pagesize=(612, 792))
    document.setTitle("Synthetic pressure specification")
    document.setFont("Helvetica", 16)
    document.drawString(72, 720, f"The maximum operating pressure shall be {pressure} bar.")
    document.save()


def register(client: httpx.Client, role: str) -> dict[str, str]:
    email = f"p15-{role}-{uuid4().hex}@example.com"
    password = f"P15-synthetic-{secrets.token_urlsafe(22)}"
    user = checked(
        client.post(
            "/auth/register",
            json={"email": email, "display_name": f"Synthetic {role}", "password": password},
        ),
        201,
    )
    return {"id": str(user["id"]), "email": email, "password": password}


def prepare(client: httpx.Client) -> None:
    if SESSION.exists():
        raise RuntimeError("a demo session already exists; clean it up before preparing another")
    DEMO_DIR.mkdir(exist_ok=True)
    users = {role: register(client, role) for role in ("owner", "reviewer", "viewer")}
    owner_token = bearer(client, users["owner"]["email"], users["owner"]["password"])
    nonce = uuid4().hex[:12]
    organization = request(
        client,
        "POST",
        "/organizations",
        owner_token,
        201,
        json={"name": "P15 synthetic demo", "slug": f"p15-demo-{nonce}"},
    )
    project = request(
        client,
        "POST",
        f"/organizations/{organization['id']}/projects",
        owner_token,
        201,
        json={"name": "Synthetic pressure review", "slug": f"p15-demo-{nonce}"},
    )
    try:
        for role in ("reviewer", "viewer"):
            request(
                client,
                "POST",
                f"/organizations/{organization['id']}/members",
                owner_token,
                201,
                json={"user_id": users[role]["id"], "role": "member"},
            )
            request(
                client,
                "POST",
                f"/projects/{project['id']}/members",
                owner_token,
                201,
                json={"user_id": users[role]["id"], "role": role},
            )
        make_pdf(DEMO_DIR / "pressure-v1.pdf", 10)
        make_pdf(DEMO_DIR / "pressure-v2.pdf", 12)
        SESSION.write_text(
            json.dumps(
                {
                    "api_url": str(client.base_url).rstrip("/"),
                    "organization_id": organization["id"],
                    "project_id": project["id"],
                    "users": users,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    except Exception:
        client.delete(
            f"/projects/{project['id']}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        raise
    print("Synthetic project and three role identities prepared.")
    print(f"Demo files and disposable sign-in details: {SESSION}")
    print("Upload pressure-v1.pdf in the UI, then run: python scripts/p15_demo.py process")


def session() -> dict[str, Any]:
    if not SESSION.exists():
        raise RuntimeError("prepare the synthetic demo first")
    return cast(dict[str, Any], json.loads(SESSION.read_text(encoding="utf-8")))


def owner_token(client: httpx.Client, record: dict[str, Any]) -> str:
    owner = record["users"]["owner"]
    return bearer(client, owner["email"], owner["password"])


def wait_ready(client: httpx.Client, token: str, version_id: str) -> None:
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        status = request(client, "GET", f"/document-versions/{version_id}", token, 200)[
            "processing_status"
        ]
        if status in {"ready", "needs_review"}:
            return
        if status in {"failed", "cancelled"}:
            raise RuntimeError("synthetic document ingestion failed")
        time.sleep(2)
    raise RuntimeError("synthetic document ingestion timed out")


def process_version(client: httpx.Client, record: dict[str, Any], version_id: str) -> None:
    token = owner_token(client, record)
    wait_ready(client, token, version_id)
    extracted = client.post(
        f"/projects/{record['project_id']}/document-versions/{version_id}/requirements/extract",
        headers={"Authorization": f"Bearer {token}"},
    )
    if extracted.status_code != 200:
        raise RuntimeError("synthetic requirement extraction failed")
    request(client, "POST", f"/document-versions/{version_id}/index", token, 200)
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        state = request(
            client, "GET", f"/document-versions/{version_id}/indexing-status", token, 200
        )["status"]
        if state == "ready":
            print("Synthetic document extraction and indexing are ready.")
            return
        if state in {"failed", "cancelled"}:
            raise RuntimeError("synthetic document indexing failed")
        time.sleep(2)
    raise RuntimeError("synthetic document indexing timed out")


def documents(client: httpx.Client, record: dict[str, Any]) -> list[dict[str, Any]]:
    token = owner_token(client, record)
    response = client.get(
        f"/projects/{record['project_id']}/documents",
        headers={"Authorization": f"Bearer {token}"},
    )
    if response.status_code != 200 or not isinstance(response.json(), list):
        raise RuntimeError("local demo documents could not be listed")
    return cast(list[dict[str, Any]], response.json())


def process(client: httpx.Client, record: dict[str, Any]) -> None:
    matching = [item for item in documents(client, record) if item["title"] == TITLE]
    if len(matching) != 1:
        raise RuntimeError(f"upload exactly one document titled {TITLE!r} in the UI")
    token = owner_token(client, record)
    response = client.get(
        f"/documents/{matching[0]['id']}/versions",
        headers={"Authorization": f"Bearer {token}"},
    )
    if response.status_code != 200:
        raise RuntimeError("local demo versions could not be listed")
    versions = response.json()
    if not isinstance(versions, list) or not versions:
        raise RuntimeError("no uploaded synthetic version exists")
    process_version(client, record, str(versions[-1]["id"]))


def add_version(client: httpx.Client, record: dict[str, Any]) -> None:
    matching = [item for item in documents(client, record) if item["title"] == TITLE]
    if len(matching) != 1:
        raise RuntimeError("upload and process the first synthetic PDF before adding version 2")
    token = owner_token(client, record)
    result = request(
        client,
        "POST",
        f"/documents/{matching[0]['id']}/versions",
        token,
        201,
        headers={"Idempotency-Key": f"p15-{uuid4().hex}"},
        files={
            "file": (
                "pressure-v2.pdf",
                (DEMO_DIR / "pressure-v2.pdf").read_bytes(),
                "application/pdf",
            )
        },
    )
    process_version(client, record, str(result["version"]["id"]))
    print("Version 2 is available in the UI after refreshing Documents.")


def cleanup(client: httpx.Client, record: dict[str, Any]) -> None:
    token = owner_token(client, record)
    response = client.delete(
        f"/projects/{record['project_id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    if response.status_code not in {202, 404}:
        raise RuntimeError("synthetic project deletion was not accepted")
    for name in ("session.json", "pressure-v1.pdf", "pressure-v2.pdf"):
        (DEMO_DIR / name).unlink(missing_ok=True)
    print("Synthetic project deletion accepted; local credentials and PDFs removed.")
    print("Empty synthetic identities and organization remain until the local database is reset.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "process", "version", "cleanup"))
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    args = parser.parse_args()
    parsed = urlparse(args.url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        print("synthetic demo is restricted to the local HTTP API", file=sys.stderr)
        return 1
    try:
        with httpx.Client(base_url=args.url, timeout=30) as client:
            if args.action == "prepare":
                prepare(client)
            else:
                record = session()
                if record["api_url"] != str(client.base_url).rstrip("/"):
                    raise RuntimeError("demo API URL differs from the prepared session")
                if args.action == "process":
                    process(client, record)
                elif args.action == "version":
                    add_version(client, record)
                else:
                    cleanup(client, record)
        return 0
    except (OSError, RuntimeError, httpx.HTTPError, KeyError, ValueError):
        print("synthetic demo step failed; check local service health and session", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
