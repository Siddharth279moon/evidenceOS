# P12 observability, local load, and cost evidence

## What is measured

The API emits W3C parented OpenTelemetry spans for HTTP, authorization, query planning, lexical/dense lookup, embedding, filters, fusion, reranking, evidence packaging, provider outcome, validation, and persistence. Upload transactions store `traceparent` in the durable ingestion outbox; indexing outboxes carry it onward. Celery headers and internal reranker HTTP headers forward only that context. Worker spans cover receipt, parsing, indexing, retry/error, and persistence. The local collector writes detailed, content-free spans to its debug log. There is no persistent trace backend or trace UI in P12.

Prometheus scrapes `/metrics` from the API, worker port 9101, and dispatcher port 9102 every 15 seconds. Metric labels are restricted to route templates, methods, numeric HTTP status, fixed processing stage/outcome, task/event, retrieval method, token direction, queue kind, and process kind. They never include user/project IDs, document text, prompts, credentials, or exception messages. Provider token counters advance only when `GenerationProvider.generate` returns a `ProviderResult`; absent calls are **unmeasured**, not a measured zero bill. Structured JSON events contain a trace ID, generated request ID, fixed event name, status and safe category. Automatic exception recording is disabled for spans, preventing provider/source text from entering trace payloads.

The provisioned Grafana dashboard `evidenceos-local` has nine panels: API scrape health, p95 latency, 5xx rate, pending queue depth/age, worker retry/failure rate, retrieval stage p95, hit count, and measured provider tokens. Prometheus alerts require sustained 5xx rates, a stale nonempty ingestion queue, or repeated terminal worker failures. They are local examples for actionable conditions, not production paging policy.

For local development, API, Prometheus, Grafana, and OTLP host ports bind to `127.0.0.1`; worker and dispatcher metric ports are accessible only on the Compose network. Staging must put metrics and OTLP on private subnets, restrict ingress to the collector/Prometheus service identities, add authenticated Grafana access, and remove the debug exporter before handling real content. No staging deployment is part of P12.

## Reproduce and inspect

```powershell
uv run alembic upgrade head
docker compose up --build -d api worker dispatcher prometheus grafana otel-collector
uv run python scripts/p12_load.py --samples-per-level 8 --max-concurrency 3 --uploads 2 --warmup 2 --deadline-seconds 120
uv run python scripts/p12_cost.py
```

The load command creates a unique synthetic user, organization, project and two DOCX files, waits for ingestion/indexing, sends authenticated lexical requests, writes `evaluation/p12-load.json`, and deletes its own project. It does not call a paid model. The bounds validator caps query samples at 30 per level, concurrency at 4, uploads at 3, warm-up at 5, and completion wait at 180 seconds. Use `http://127.0.0.1:33300/d/evidenceos-local` for the dashboard, `http://127.0.0.1:9090/targets` for scrape health, and `docker compose logs otel-collector` for trace stages. Worker and dispatcher metrics are not published on host ports.

## Measured local run, 2026-12-05

The host reported Windows 11 build 26300, 20 logical CPUs and Python 3.13.7. Docker Desktop reported 20 CPUs and 8,175,071,232 bytes (7.61 GiB) of VM memory. Host CPU model and physical RAM were unavailable from the restricted session. The stack used one Celery worker, PostgreSQL/pgvector, Redis and MinIO from Compose; default BGE CPU indexing ran after ingestion. Queries were lexical `top_k=3`, so no query embedding/reranker or OpenAI call was made. The synthetic corpus was two 12-paragraph DOCX documents. Warm-up was two queries; each measured concurrency level contained eight requests. This is a short local probe, not a capacity estimate.

| Path | Samples | Concurrency | p50 | p95 | Throughput | Errors/timeouts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Authenticated lexical query | 8 | 1 | 31.9 ms | 37.4 ms | 3.364/s | 0/0 |
| Authenticated lexical query | 8 | 3 | 35.8 ms | 43.8 ms | 6.576/s | 0/0 |
| Synthetic ingestion to ready | 2 documents | 1 worker | n/a | n/a | 0.578 documents/s | 0/0 |

The two ingestions completed in 3.462 seconds. The scraped ingestion queue maximum was 0; the 15-second scrape interval can miss a short queue spike, so this establishes only that no persistent backlog was observed. The project grew from 0 to 26 chunks and about 79,976 bytes of project vector column data; the global `chunks` relation grew from 73,728 to 417,792 bytes before the synthetic project was deleted. Global relation size is influenced by existing rows and PostgreSQL allocation, so it is not a per-project storage bill.

From 18 API retrieval observations (16 measured plus two warm-up), the stage histogram sums/counts were: lexical 105.90 ms/18 = **5.88 ms mean**, persistence 43.38 ms/18 = 2.41 ms, authorization 34.66 ms/18 = 1.93 ms, and filter construction 1.37 ms/18 = 0.08 ms. Lexical SQL lookup was the largest instrumented retrieval stage in this run. End-to-end p50 was about 32–36 ms, so these stage means do not explain all HTTP/client overhead. No optimization was performed from this small sample.

The Prometheus targets for API, worker, dispatcher and Prometheus reported `up`. Grafana's provisioned dashboard API returned nine panels, and its Prometheus datasource proxy returned an application series with 18 successful lexical request observations. Collector debug output contained `evidenceos.http`, `evidenceos.authorization`, `evidenceos.lexical`, `evidenceos.filters`, `evidenceos.persistence`, `evidenceos.worker.ingestion`, `evidenceos.parsing`, and `evidenceos.indexing` spans. Integration tests captured one complete successful grounded query trace with provider and validation spans, and a failed then retried ingestion trace sharing the upload API trace ID. The latter used a controlled transient object-storage fault against a disposable test database; no existing project was disturbed. Without an OpenAI credential, live local load had no generation span or measured provider usage. Tests cover the explicit provider-unavailable outcome.

After the final image rebuild and a Docker Desktop restart, `evaluation/p12-smoke.json` recorded a separate one-document, four-query smoke run (four successful queries, zero errors/timeouts). All ten Compose services were healthy, all four Prometheus targets were `up`, and Grafana's datasource proxy returned the four successful application request samples. The collector again received query and ingestion spans. This smoke run did not replace the eight-sample-per-level load report above.

## Hypothetical monthly cost scenario

`scripts/p12_cost.py` uses explicit hypothetical USD rates, not current provider prices. The default scenario assumes 10,000 requests/month, 0.25 provider calls/request, 2,000 input and 400 output tokens/call, $1 per million input tokens, $4 per million output tokens, and $100/month infrastructure. Arithmetic yields 2,500 hypothetical calls, 5 million input tokens, 1 million output tokens, $5 input + $4 output + $100 infrastructure = **$109/month projected**. These rates and infrastructure amount are illustrative, not a quote, invoice, observed API spend or cloud bill. The local load run made no paid-model calls; provider spend is unmeasured.

## Limits and remaining work

The collector debug exporter has no searchable retention. Prometheus counters reset on container restart and the single-process worker metric server assumes the local `--concurrency=1` setting. The 15-second scrape interval limits visibility into sub-second queue peaks. The load sample is small and synthetic, excludes dense/reranked and paid generation load, and says nothing about production scale or answer quality. P10 held-out lexical Recall@3 remains **0/7**; the passing latency probe does not change that finding.
