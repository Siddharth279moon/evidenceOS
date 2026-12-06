# syntax=docker/dockerfile:1.7
FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS builder

ENV UV_VERSION=0.8.22 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON=/usr/bin/python3.12

WORKDIR /app
RUN apt-get update \
    && apt-get install --yes --no-install-recommends python3.12=3.12.3-1ubuntu0.18 python3.12-venv=3.12.3-1ubuntu0.18 ca-certificates \
    && python3.12 -m venv /opt/uv-bootstrap \
    && /opt/uv-bootstrap/bin/pip install --no-cache-dir "uv==${UV_VERSION}" \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/opt/uv-bootstrap/bin:${PATH}"

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev
RUN /app/.venv/bin/python -c "from sentence_transformers import SentenceTransformer; m=SentenceTransformer('BAAI/bge-base-en-v1.5', revision='a5beb1e3e68b9ab74eb54cfd186867f64f240e1a', device='cpu'); m.save_pretrained('/app/models/bge-base-en-v1.5-a5beb1e')"
RUN /app/.venv/bin/python -c "from sentence_transformers import CrossEncoder; m=CrossEncoder('cross-encoder/ms-marco-MiniLM-L6-v2', revision='233902d25c440f23af6f7d6e94d2946bac0bee0a', device='cpu'); m.save_pretrained('/app/models/ms-marco-MiniLM-L6-v2-233902d')"

FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS runtime

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    EVIDENCEOS_EMBEDDING_MODEL_PATH=/app/models/bge-base-en-v1.5-a5beb1e \
    EVIDENCEOS_RERANKER_MODEL_PATH=/app/models/ms-marco-MiniLM-L6-v2-233902d

RUN apt-get update \
    && apt-get upgrade --yes \
    && apt-get install --yes --no-install-recommends python3.12=3.12.3-1ubuntu0.18 libgomp1 tesseract-ocr=5.3.4-1build5 tesseract-ocr-eng=1:4.1.0-2 \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system evidenceos \
    && useradd --system --gid evidenceos --home-dir /app --shell /usr/sbin/nologin evidenceos

WORKDIR /app
COPY --from=builder --chown=evidenceos:evidenceos /app/.venv /app/.venv
COPY --from=builder --chown=evidenceos:evidenceos /app/models /app/models
COPY --chown=evidenceos:evidenceos src ./src
COPY --chown=evidenceos:evidenceos migrations ./migrations
COPY --chown=evidenceos:evidenceos alembic.ini ./alembic.ini
COPY --chown=evidenceos:evidenceos scripts/p14_migrate.py ./scripts/p14_migrate.py
COPY --chown=evidenceos:evidenceos scripts/p14_provider_smoke.py ./scripts/p14_provider_smoke.py
COPY --chown=evidenceos:evidenceos scripts/p10_evaluate.py ./scripts/p10_evaluate.py
COPY --chown=evidenceos:evidenceos scripts/p14_endpoint_evaluate.py ./scripts/p14_endpoint_evaluate.py
COPY --chown=evidenceos:evidenceos evaluation/p10 ./evaluation/p10

USER evidenceos
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]
CMD ["uvicorn", "evidenceos.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
