# EvidenceOS

**Problem.** Engineering specifications change across PDF and DOCX revisions. A useful answer needs traceable source evidence, visible conflicts, and human review. EvidenceOS is a local, multi-tenant prototype for that workflow.

```text
React reviewer UI → FastAPI → PostgreSQL + pgvector
                         ↘ Celery / Redis → PDF/DOCX parsing, OCR, indexing
                         ↘ S3-compatible local Silo object storage
                         ↘ Prometheus / Grafana observability
```

**Capabilities.** Versioned upload and ingestion; lexical, dense, and fused plus reranked retrieval; grounded answers with citations and refusal controls; structured requirement extraction, conflict reconciliation, reviewer decisions, tenant isolation, audit, deletion, and evaluation reports. The answer provider in the local demo is **deterministic test code**, not OpenAI.

**Five-minute local start** (first image download and build may take longer): install Python 3.12, [uv 0.8.22](https://docs.astral.sh/uv/), Node 22, and Docker Compose; then from the repository root:

```powershell
Copy-Item .env.example .env
python scripts/tasks.py install
docker compose up --build --detach --wait
python scripts/tasks.py migrate
cd frontend
npm ci
npm run dev
```

Open <http://127.0.0.1:5173>. For a disposable synthetic journey with ready-to-use identities and documents, follow [the local demo guide](docs/p15-local-demo.md). [Real local UI captures](#local-ui-captures) are below. This release has no video.

**Verified evidence.** The frozen P10 lexical held-out Recall@3 is **0/7**. An authenticated local endpoint comparison on the same 16 cases measured lexical **0/7**, dense **6.5/7**, and explicit fused plus reranked **7/7** held-out Recall@3; the last two failed the empty-retrieval refusal check. Dense is the answer API default; fused plus reranked is an explicit mode. See [method, caveats, and reports](docs/p15-retrieval-comparison.md). Backend tests, frontend checks, a Docker-backed browser journey from a separate public checkout, migration checks, and the small evaluation regression gate passed locally. [GitHub Actions run 47652661140](https://github.com/Siddharth279moon/evidenceOS/actions/runs/47652661140) passed backend, frontend, and infrastructure jobs for the [tagged v0.1.0 release](https://github.com/Siddharth279moon/evidenceOS/releases/tag/v0.1.0). Exact release evidence is in [the P15 record](docs/p15-release-record.md).

**Security boundary and limits.** Local Compose uses development credentials and loopback ports. The synthetic demo has no paid provider calls. Tenant and role checks and deletion tests exist, but this is **not production validated**. AWS infrastructure and OIDC deployment were designed and locally validated; nothing was deployed to AWS. No live HTTPS, cloud rollback, or live provider behavior was verified. The locally scanned app image still has **13 high** vulnerability findings. Local evaluation is small and synthetic, and its numbers are not general accuracy claims.

## Local UI captures

These are browser captures of the real local React UI and backend test fixture, with synthetic data and the deterministic test provider. They are not a hosted demo.

| Citation | Review | Evaluation |
| --- | --- | --- |
| ![Local citation screen](docs/assets/local-citation.png) | ![Local review screen](docs/assets/local-review.png) | ![Local evaluation screen](docs/assets/local-evaluation.png) |

## Reproduce the checks

```powershell
uv sync --all-groups --frozen
uv run ruff format --check .
python scripts/tasks.py lint
python scripts/tasks.py typecheck
python scripts/tasks.py test
python scripts/tasks.py test-integration
uv run python scripts/p10_evaluate.py --split ci --gate
uv run python scripts/scan_secrets.py .
```

For the real local browser journey run `cd frontend; npm run test:e2e`; see [the demo guide](docs/p15-local-demo.md) for service setup and cleanup. The endpoint retrieval comparison can be reproduced with `python scripts/p14_endpoint_evaluate.py --base-url http://127.0.0.1:8000 --output evaluation/p15/reports` against the running local stack. This uses synthetic documents and deletes its temporary projects.

## Architecture and release evidence

- [Project blueprint](evidenceos_project_blueprint.md), [data model](docs/data-model.md), [ADRs](docs/decisions/), [P10 dataset and scoring](evaluation/p10/), [retrieval comparison](docs/p15-retrieval-comparison.md).
- [Zero-cost release decision](docs/decisions/ADR-0009-zero-cost-portfolio-release.md), [publication audit](docs/p15-publication-audit.md), and [AWS design, inactive](docs/p14-staging-operations.md).
- [Local demo and real screenshot guide](docs/p15-local-demo.md) and [truthful portfolio language](docs/p15-portfolio.md).

To stop services while preserving local volumes: `docker compose down`. Never place real confidential engineering files in the synthetic demo.

## License

No code license is specified for this portfolio repository. The three synthetic source documents listed in [the dataset manifest](data/dataset-manifest.yaml) carry a CC0 declaration; that declaration does not apply to the application code.

The local object-store container is [PGSTY Silo](https://github.com/pgsty/silo), an AGPL-3.0-or-later MinIO fork. Its source, license, and third-party notices are maintained by that project. EvidenceOS runs it as a separate S3-compatible service and does not include its code or image in this repository.
