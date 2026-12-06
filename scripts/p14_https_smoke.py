"""Public same-origin TLS and API health checks, with no test credentials."""

from __future__ import annotations

import argparse

import httpx


def check(base: str) -> None:
    if not base.startswith("https://"):
        raise ValueError("staging endpoint must use HTTPS")
    with httpx.Client(base_url=base, timeout=10, follow_redirects=False) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")
        page = client.get("/")
        report = client.get("/evaluation/held_out.json")
    if live.status_code != 200 or live.json().get("status") != "alive":
        raise RuntimeError("API liveness failed")
    if ready.status_code != 200 or ready.json().get("status") != "ready":
        raise RuntimeError("API dependency readiness failed")
    if page.status_code != 200 or "<html" not in page.text.lower():
        raise RuntimeError("reviewer frontend unavailable")
    if report.status_code != 200 or report.json().get("split") != "held_out":
        raise RuntimeError("generated offline report unavailable")
    print("HTTPS, API liveness/readiness, frontend, and offline report passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    check(parser.parse_args().base)
