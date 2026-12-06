from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from evidenceos.observability import parent_context, setup_telemetry, span
from evidenceos.reranking.provider import (
    CrossEncoderReranker,
    RerankCandidate,
    Reranker,
    ScorePayload,
    ScoreRequest,
    ScoreResponse,
)


def create_reranker_app(provider: Reranker | None = None) -> FastAPI:
    setup_telemetry("evidenceos-reranker", os.environ.get("EVIDENCEOS_OTLP_HTTP_ENDPOINT"))
    model_path = os.environ.get("EVIDENCEOS_RERANKER_MODEL_PATH")
    batch_size = int(os.environ.get("EVIDENCEOS_RERANKER_BATCH_SIZE", "8"))
    concurrency = int(os.environ.get("EVIDENCEOS_RERANKER_CONCURRENCY", "1"))
    holder: dict[str, Reranker] = {}
    semaphore = asyncio.Semaphore(concurrency)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        del app
        holder["provider"] = provider or CrossEncoderReranker(model_path, batch_size=batch_size)
        yield

    app = FastAPI(
        title="EvidenceOS internal reranker", docs_url=None, redoc_url=None, lifespan=lifespan
    )

    @app.middleware("http")
    async def continue_trace(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        with span(
            "evidenceos.reranker.http", parent=parent_context(request.headers.get("traceparent"))
        ):
            return await call_next(request)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "live"}

    @app.get("/health/ready")
    async def ready() -> dict[str, object]:
        current = holder.get("provider")
        if current is None:
            raise HTTPException(status_code=503, detail="reranker unavailable")
        description = current.describe()
        return {
            "status": "ready",
            "model_id": description.model_id,
            "revision": description.revision,
        }

    @app.post("/score", response_model=ScoreResponse)
    async def score(request: ScoreRequest) -> ScoreResponse:
        current = holder.get("provider")
        if current is None:
            raise HTTPException(status_code=503, detail="reranker unavailable")
        if semaphore.locked():
            raise HTTPException(status_code=503, detail="reranker busy")
        candidates = [RerankCandidate(**item.model_dump()) for item in request.candidates]
        try:
            async with semaphore:
                scores = await asyncio.to_thread(current.score, request.query, candidates)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="reranker scoring failed") from exc
        return ScoreResponse(
            description=asdict(current.describe()),
            scores=[ScorePayload(**asdict(item)) for item in scores],
        )

    return app


app = create_reranker_app()
