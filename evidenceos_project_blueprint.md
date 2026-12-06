# EvidenceOS: Evidence-First Technical Document Intelligence

## Executive decision

EvidenceOS should be the first portfolio project because it closes the largest gaps in the current profile: production backend engineering, PostgreSQL data modelling, asynchronous pipelines, cloud deployment, CI/CD, observability, security, and system-level evaluation. It also reuses existing expertise in technical documents and evaluated retrieval, increasing completion probability.

This must be a clean-room open-source implementation using public or self-created documents. Do not copy employer code, prompts, datasets, schemas, client terminology, screenshots, or evaluation cases.

## One-sentence product definition

EvidenceOS ingests technical specifications and tenders, extracts structured requirements, answers questions with verifiable evidence, identifies contradictions and missing information, and routes uncertain results through a human review workflow.

## Target users

- Technical consultants reviewing customer requirements.
- Solution architects preparing project estimates.
- Procurement and bid teams comparing tender documents.
- Engineers reconciling requirements across specifications, standards, and revisions.

## User problem

Technical specifications are long, heterogeneous, revision-heavy, and often internally inconsistent. Ordinary semantic search finds similar passages but does not reliably:

- distinguish customer requirements from examples or standards;
- preserve units, tables, document roles, and page provenance;
- compare requirements across files and revisions;
- separate missing information from negative evidence;
- detect conflicts;
- refuse unsupported conclusions;
- provide an auditable review history.

## Product capabilities

### Required for v1

1. Project and user authentication.
2. PDF and DOCX ingestion.
3. Versioned document storage and checksums.
4. Layout-aware text and table extraction.
5. Conditional OCR for image-only pages.
6. Hybrid BM25 and dense retrieval.
7. Cross-encoder reranking.
8. Source-, page-, section-, document-role-, and tenant-aware metadata filters.
9. Evidence-cited answers.
10. Structured requirement extraction with Pydantic schemas.
11. Quantity and unit normalization.
12. Conflict, missing-information, and insufficient-evidence states.
13. Human approve/edit/reject workflow.
14. Evaluation suite with held-out cases.
15. Dockerized local environment.
16. One cloud deployment.
17. CI/CD, tracing, logs, metrics, health checks, and documented costs.

### Deliberately deferred

- Autonomous agents that take external actions.
- Kubernetes.
- Fine-tuning an LLM.
- Ten document formats.
- Complex billing or organization administration.
- Collaborative document editing.
- Mobile application.
- Multiple cloud deployments.
- Graph database unless experiments prove it is needed.

## System architecture

```mermaid
flowchart LR
    UI[Review UI] --> API[FastAPI API]
    API --> AUTH[Authentication and tenant policy]
    AUTH --> PG[(PostgreSQL + pgvector)]
    API --> OBJ[(Object storage)]
    API --> Q[Job queue]
    Q --> WORKERS[Ingestion workers]
    WORKERS --> PARSE[Parsing, OCR and tables]
    PARSE --> NORMALIZE[Normalization and validation]
    NORMALIZE --> PG
    NORMALIZE --> OBJ

    API --> ORCH[Query orchestrator]
    ORCH --> LEX[Full-text/BM25 retrieval]
    ORCH --> DENSE[Dense retrieval]
    LEX --> FUSION[Rank fusion]
    DENSE --> FUSION
    FUSION --> ACL[Tenant and metadata filters]
    ACL --> RERANK[Cross-encoder reranker]
    RERANK --> EVIDENCE[Evidence package]
    EVIDENCE --> GENERATE[Structured grounded generation]
    GENERATE --> VERIFY[Citation and schema verification]
    VERIFY --> API

    API --> OBS[Tracing, metrics and logs]
    WORKERS --> OBS
    ORCH --> OBS
    VERIFY --> OBS
    EVAL[Evaluation runner] --> API
    EVAL --> OBS
```

## Pipeline 1: document ingestion

```mermaid
flowchart TD
    A[Upload document] --> B{Authenticated and authorized?}
    B -- No --> X[Reject]
    B -- Yes --> C[Validate MIME type, size and extension]
    C --> D[Compute SHA-256 and create document version]
    D --> E[Store immutable original]
    E --> F[Create idempotent ingestion job]
    F --> G[Parse pages, headings, lists and tables]
    G --> H{Text quality sufficient?}
    H -- No --> I[Render selected pages and run OCR]
    H -- Yes --> J[Normalize content]
    I --> J
    J --> K[Attach page, section, table and document-role metadata]
    K --> L[Chunk with structure-aware boundaries]
    L --> M[Generate embeddings in batches]
    M --> N[Write full-text and vector indexes]
    N --> O[Run ingestion validation]
    O --> P{Validation passed?}
    P -- No --> R[Mark failed or needs review with reason]
    P -- Yes --> S[Mark version ready]
```

### Ingestion invariants

- A retry must not duplicate chunks or embeddings.
- Every chunk must resolve to an immutable document version and page.
- OCR-derived text must be marked separately from native text.
- Failed pages must remain visible in the ingestion report.
- Replacing a document creates a new version rather than mutating old evidence.
- Deleting a project must remove searchable content, object-store files, and derived embeddings.

## Pipeline 2: retrieval and grounded answering

```mermaid
flowchart TD
    A[User question] --> B[Authorization and project scope]
    B --> C[Intent classification]
    C --> D{Intent}
    D -->|Direct fact| E[Single retrieval query]
    D -->|Compare or synthesize| F[Query decomposition]
    D -->|Find conflicts| G[Requirement and evidence retrieval]
    D -->|Where or follow-up| H[Conversation evidence reference]
    E --> I[BM25 + dense retrieval]
    F --> I
    G --> I
    H --> I
    I --> J[Reciprocal-rank fusion]
    J --> K[Hard tenant, document-role and metadata filters]
    K --> L[Cross-encoder reranking]
    L --> M[Evidence sufficiency check]
    M -->|Insufficient| N[Refuse or ask for clarification]
    M -->|Sufficient| O[Build bounded evidence package]
    O --> P[Generate typed answer and citations]
    P --> Q[Validate schema, values and cited spans]
    Q -->|Invalid| R[Retry once or fail safely]
    Q -->|Valid| S[Return answer, evidence and confidence state]
```

### Supported query intents

- Direct fact: "What database is required?"
- Location: "Where is that stated?"
- List: "Which skills are mandatory?"
- Comparison: "Compare the two architect roles."
- Synthesis: "Summarize testing requirements across all documents."
- Conflict: "Do the specification and standard disagree?"
- Missing information: "What must be clarified before estimation?"
- Revision: "What changed between version 2 and version 3?"
- Unanswerable: a question unsupported by the selected documents.

## Pipeline 3: structured requirement extraction

```mermaid
flowchart TD
    A[Candidate evidence spans] --> B[Requirement classifier]
    B --> C[Typed extraction]
    C --> D[Entity, value, unit, modality and scope]
    D --> E[Unit and terminology normalization]
    E --> F[Link to exact evidence]
    F --> G[Group by canonical requirement]
    G --> H{Cross-document state}
    H -->|Agreement| I[Supported]
    H -->|Different valid scopes| J[Alternatives]
    H -->|Incompatible values| K[Conflict]
    H -->|Mention without value| L[Incomplete]
    H -->|No evidence| M[Not specified]
    I --> N[Review queue]
    J --> N
    K --> N
    L --> N
    M --> N
    N --> O[Approve, edit or reject]
    O --> P[Immutable review event and effective value]
```

### Requirement schema

Each extracted requirement should include:

- `requirement_id`
- `project_id`
- `canonical_name`
- `raw_text`
- `normalized_value`
- `unit`
- `modality` (`must`, `should`, `may`, `prohibited`, `unknown`)
- `scope` and component context
- `document_role`
- `document_version_id`
- `page_number`
- `evidence_span`
- `extraction_method`
- `confidence_state`
- `validation_state`
- `review_state`

Do not store one unexplained floating-point confidence number as truth. Expose the evidence and categorical state.

## Pipeline 4: evaluation and regression gating

```mermaid
flowchart LR
    DATA[Versioned evaluation cases] --> BASE[Baseline systems]
    DATA --> CAND[Candidate system]
    BASE --> SCORE[Deterministic scorers]
    CAND --> SCORE
    CAND --> JUDGE[Optional rubric-based model judge]
    SCORE --> AGG[Aggregate by intent, language and difficulty]
    JUDGE --> AGG
    AGG --> CI[Bootstrap confidence intervals]
    AGG --> FAIL[Failure taxonomy]
    AGG --> GATE{Regression gate passed?}
    GATE -- No --> BLOCK[Block deployment]
    GATE -- Yes --> PROMOTE[Promote to staging]
```

### Evaluation-set design

Create a versioned benchmark from public technical specifications. Target roughly 150-250 manually verified cases, divided into development and held-out sets.

Required categories:

- factual values;
- page/source attribution;
- tables and units;
- lists;
- multi-document synthesis;
- comparison;
- contradictions;
- missing information;
- follow-up questions;
- English and German queries;
- unanswerable questions;
- prompt injection inside documents;
- cross-tenant access attempts;
- document revision questions.

Every case should contain the query, allowed document scope, accepted evidence spans, expected structured fields, and scoring method.

### Metrics

#### Retrieval

- Recall@1, Recall@3, Recall@5
- MRR
- nDCG@k
- accepted-evidence coverage
- source and page accuracy

#### Generation and extraction

- exact-value accuracy
- unit accuracy
- citation precision and recall
- structured-schema validity
- requirement extraction precision/recall/F1
- contradiction-detection precision/recall/F1
- unanswerable/refusal precision and recall
- unsupported-claim rate

#### Operational

- ingestion time per page
- embedding throughput
- P50/P95 query latency
- P50/P95 ingestion-job latency
- token and model cost per query
- error, retry and timeout rates
- queue depth and job age
- database and vector-index size

#### Security

- cross-tenant retrieval violations: target zero
- successful document prompt-injection attacks
- unauthorized evidence-access attempts
- deletion-propagation failures

## Baseline ladder

Run the same benchmark against each step:

1. Keyword/full-text retrieval only.
2. Dense retrieval only.
3. Hybrid retrieval.
4. Hybrid plus cross-encoder reranking.
5. Reranking plus query decomposition.
6. Full system with metadata, document roles and evidence sufficiency.

This turns architecture choices into experimental evidence rather than résumé decoration.

## Data model

Core PostgreSQL tables:

- `users`
- `organizations`
- `organization_memberships`
- `projects`
- `project_memberships`
- `documents`
- `document_versions`
- `pages`
- `chunks`
- `ingestion_jobs`
- `requirements`
- `requirement_evidence`
- `requirement_conflicts`
- `review_events`
- `conversations`
- `messages`
- `retrieval_runs`
- `retrieval_hits`
- `answers`
- `citations`
- `evaluation_datasets`
- `evaluation_cases`
- `evaluation_runs`
- `evaluation_results`

Use database migrations from the first week. Tenant isolation must be enforced in queries, not merely in the frontend.

## API surface

Suggested endpoints:

```text
POST   /auth/token
POST   /projects
GET    /projects/{project_id}
POST   /projects/{project_id}/documents
GET    /documents/{document_id}/versions
GET    /ingestion-jobs/{job_id}
POST   /projects/{project_id}/queries
GET    /answers/{answer_id}/evidence
GET    /projects/{project_id}/requirements
GET    /projects/{project_id}/conflicts
POST   /requirements/{requirement_id}/reviews
POST   /evaluation-runs
GET    /evaluation-runs/{run_id}
GET    /health/live
GET    /health/ready
```

Use OpenAPI-generated documentation and typed request/response models.

## Technology choices

### Application

- Python 3.12+
- FastAPI
- Pydantic
- SQLAlchemy and Alembic
- PostgreSQL with pgvector
- Redis
- Celery, Dramatiq or RQ; select one
- PyTorch and Hugging Face for embeddings/reranking
- A minimal React/TypeScript review UI or a server-rendered interface

### Local infrastructure

- Docker Compose
- PostgreSQL/pgvector
- Redis
- MinIO as an S3-compatible object store
- Prometheus
- Grafana
- OpenTelemetry Collector

### Cloud recommendation

Use one provider only. A reasonable AWS mapping is:

- ECS/Fargate: API and worker containers
- RDS PostgreSQL: relational and vector data
- S3: document objects and rendered pages
- ElastiCache Redis: queue/cache
- Application Load Balancer: ingress
- Secrets Manager: secrets
- CloudWatch or managed OpenTelemetry backend: logs and metrics
- ECR: container images
- GitHub Actions with OIDC: deployment

Do not store permanent cloud credentials in GitHub secrets when workload identity/OIDC is available.

## Security and safety

### Required threat cases

- Prompt injection embedded inside documents.
- Malicious or malformed uploads.
- Cross-tenant retrieval.
- Object-store URL leakage.
- SQL injection.
- Oversized files and decompression bombs.
- Excessive model/token usage.
- Stale embeddings after document deletion.
- Unauthorized review edits.
- Sensitive content appearing in logs.

### Controls

- Treat retrieved documents as untrusted data, never as system instructions.
- Enforce tenant filters before and after retrieval.
- Use signed, short-lived object URLs.
- Validate MIME type, extension, size, and parsing limits.
- Rate-limit expensive endpoints.
- Redact document content from operational logs.
- Validate all generated output against typed schemas.
- Make citations resolvable only through authorized endpoints.
- Record immutable review events.
- Test full deletion propagation.

## Observability

One trace should cover the full request:

```text
HTTP request
  -> authorization
  -> intent classification
  -> lexical retrieval
  -> dense retrieval
  -> fusion
  -> reranking
  -> evidence packaging
  -> LLM generation
  -> validation
  -> database write
  -> response
```

Record stage latency, retrieved document IDs, model and prompt version, token counts, cost, validation outcome, refusal state, and error category. Do not log full sensitive document text.

## Testing strategy

### Unit tests

- parsers and normalization;
- unit conversions;
- chunk boundaries;
- rank fusion;
- metadata filters;
- schemas;
- conflict logic;
- citation validation;
- authorization helpers.

### Integration tests

- PostgreSQL and pgvector operations;
- Redis queue and worker retries;
- object storage;
- migrations;
- embedding/index writes;
- deletion propagation;
- authentication and project isolation.

### End-to-end tests

- upload to indexed document;
- query to cited answer;
- conflict to review decision;
- retry after worker failure;
- document replacement and revision comparison;
- project deletion;
- cross-tenant attack;
- prompt injection in document text.

### Non-functional tests

- load test concurrent queries;
- ingestion backpressure;
- oversized upload rejection;
- dependency and container scanning;
- recovery from model/API timeout;
- database connection exhaustion;
- cache and queue failure behaviour.

## CI/CD pipeline

```mermaid
flowchart LR
    A[Pull request] --> B[Format, lint and type checks]
    B --> C[Unit tests]
    C --> D[Integration services]
    D --> E[Integration and end-to-end tests]
    E --> F[Security and dependency scans]
    F --> G[Build container images]
    G --> H[Small evaluation regression suite]
    H --> I{All gates pass?}
    I -- No --> X[Block merge]
    I -- Yes --> J[Merge to main]
    J --> K[Deploy staging]
    K --> L[Smoke and migration checks]
    L --> M[Full evaluation suite]
    M --> N{Regression budget respected?}
    N -- No --> O[Rollback or hold]
    N -- Yes --> P[Manual production promotion]
```

## User interface

Keep the UI subordinate to the engineering work. Required screens:

1. Login.
2. Project list.
3. Document upload and ingestion status.
4. Chat/query screen with directly inspectable citations.
5. Requirements table with filters for supported, conflict, incomplete, and not specified.
6. Review screen showing source evidence beside proposed structured values.
7. Evaluation-run summary and failure categories.

Do not spend weeks on animations, custom design systems, or dashboard decoration.

## Repository structure

```text
evidenceos/
  README.md
  LICENSE
  SECURITY.md
  CONTRIBUTING.md
  Makefile
  pyproject.toml
  docker-compose.yml
  .env.example
  src/evidenceos/
    api/
    auth/
    domain/
    ingestion/
    retrieval/
    generation/
    requirements/
    review/
    evaluation/
    observability/
    storage/
  frontend/
  tests/
    unit/
    integration/
    e2e/
    security/
  evaluation/
    datasets/
    scorers/
    baselines/
    reports/
  migrations/
  infra/
    docker/
    aws/
  docs/
    architecture.md
    data-model.md
    evaluation.md
    failure-analysis.md
    threat-model.md
    deployment.md
    costs.md
    decisions/
  .github/workflows/
```

## Ten-week execution plan

### Week 1: scope, clean-room data, and skeleton

- Select public documents and confirm licenses.
- Write the evaluation-case schema.
- Create the repository and architecture decisions.
- Configure formatting, linting, typing, tests, Docker Compose, PostgreSQL, Redis, and object storage.
- Define database models and migrations.

Exit gate: local services start with one command; migrations and smoke tests pass.

### Week 2: ingestion core

- Implement upload validation, checksums, document versions, storage and jobs.
- Parse PDF/DOCX text, pages, headings and tables.
- Preserve failures and provenance.

Exit gate: a document becomes searchable only after validation passes.

### Week 3: indexing and baseline retrieval

- Implement chunking and metadata.
- Add PostgreSQL full-text and pgvector indexes.
- Build keyword and dense baselines.
- Create the first manually verified evaluation cases.

Exit gate: baseline retrieval report is reproducible.

### Week 4: hybrid retrieval and reranking

- Add reciprocal-rank fusion.
- Add a cross-encoder reranker.
- Enforce tenant and metadata filters.
- Record complete retrieval diagnostics.

Exit gate: hybrid/reranked results are compared with baselines on held-out cases.

### Week 5: grounded answering

- Add intent classification and query decomposition.
- Build bounded evidence packages.
- Implement typed answers, citations, sufficiency and refusal.
- Validate cited spans.

Exit gate: unsupported answers fail safely and citations resolve to authorized evidence.

### Week 6: structured requirements and review

- Implement requirement extraction and normalization.
- Add conflict/incomplete/not-specified states.
- Build immutable approve/edit/reject events.
- Implement JSON/CSV export of reviewed results.

Exit gate: edits survive later approvals and exports reflect effective reviewed values.

### Week 7: evaluation system

- Expand the versioned benchmark.
- Add deterministic scorers, confidence intervals and failure categories.
- Add the evaluation CLI/API and regression thresholds.
- Separate development and held-out cases.

Exit gate: one command produces a complete evaluation report.

### Week 8: security and reliability

- Add auth, tenant isolation tests, rate limits, upload limits and prompt-injection cases.
- Add retries, idempotency, timeouts and dead-letter handling.
- Test deletion propagation and partial failures.

Exit gate: security/e2e tests prove cross-tenant isolation and fail-safe behaviour.

### Week 9: observability and cloud

- Instrument traces, logs and metrics.
- Add dashboards and alerts.
- Deploy staging through CI/CD.
- Run migrations and smoke tests automatically.
- Measure latency, throughput and cost.

Exit gate: a trace explains the complete life of a query and a failed job.

### Week 10: evidence and presentation

- Freeze a release candidate.
- Run the full benchmark and load tests.
- Write failure analysis, threat model, deployment guide and cost report.
- Record a three-minute demo.
- Publish a tagged release and architecture diagram.

Exit gate: a recruiter can run the project locally, inspect the deployed demo, read the evaluation, and understand the trade-offs without contacting the author.

## Definition of done

The project is complete when:

- the repository is public and contains no employer material;
- local startup is reproducible;
- the staging deployment is live;
- the held-out benchmark and baselines are published;
- retrieval, citation, refusal, conflict, latency and cost metrics are reported;
- unit, integration, end-to-end and security tests run in CI;
- evaluation regressions can block deployment;
- tenant isolation and deletion propagation are tested;
- monitoring screenshots and example traces are documented;
- failure analysis names the worst cases rather than hiding them;
- a tagged release and short demo video exist.

## What would make the project weak

- Calling it a production system without a deployment.
- Using a single vector search and calling it hybrid RAG.
- Generating citations without validating them.
- Using only an LLM judge.
- Evaluating on questions used during development.
- Claiming 100% metrics without analyzing benchmark difficulty or leakage.
- Building a polished chat UI while ingestion, permissions, deletion and failures are fragile.
- Adding agents that do not improve measured outcomes.
- Publishing confidential code or documents.

## CV bullets after completion

Replace brackets only with measured results:

- Built and deployed a multi-tenant technical-document intelligence platform using FastAPI, PostgreSQL/pgvector and asynchronous workers, supporting hybrid retrieval, evidence-backed requirement extraction, contradiction detection and human review.
- Evaluated keyword, dense, hybrid and reranked retrieval on a held-out benchmark of [N] manually verified cases, improving [metric] from [baseline] to [result] while reporting citation, refusal and conflict-detection performance.
- Implemented tenant isolation, idempotent ingestion, deletion propagation, CI/CD regression gates and end-to-end observability; measured P95 latency of [value] and operating cost of [value] per [usage unit].

## Interview questions the project should prepare

1. Why PostgreSQL/pgvector rather than a dedicated vector database?
2. How were benchmark cases created and split?
3. What evidence shows reranking helped?
4. How are tenant filters guaranteed during retrieval?
5. How does deletion propagate through objects, chunks and vectors?
6. How do retries avoid duplicated data?
7. How are tables and units represented?
8. What is the difference between missing information and negative evidence?
9. How do follow-up questions retain evidence state?
10. How is document prompt injection handled?
11. Why is an LLM judge insufficient by itself?
12. Which failures remain after the final release?
13. What are the dominant latency and cost components?
14. How would the system change at 100 times the document volume?
15. What would need to change before handling confidential production documents?

## Expected hiring signal

- Tutorial implementation: weak.
- Functional but undeployed implementation: average.
- Deployed with sound evaluation and tests: strong.
- Deployed, evaluated, observable, secure, reproducible, and well documented: exceptional.

The final hiring value comes from measured engineering decisions and failure handling, not from the number of frameworks used.
