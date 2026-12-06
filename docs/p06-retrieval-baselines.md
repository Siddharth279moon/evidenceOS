# P06 retrieval baselines

## Runtime contract

P06 indexes only the active P05 extraction run. Chunks distinguish exact
`evidence_text` from bounded `context_prefix` and `embedding_text`; future citations
must use only evidence text. Block, table, and cell mapping tables preserve ordered
source/chunk spans, source locator, section, location, extraction method, and table-row
coverage. Database constraints enforce tenant ownership, uniqueness, counts, hashes,
active-run exclusivity, and complete embedding metadata.

Defaults are target 320, maximum 448, overlap 32, maximum context 48, 20 table rows,
and 10,000 chunks per document. The 448-token evidence ceiling plus 48-token context
budget stays below BGE's 512-token maximum. Empty evidence is ignored; OCR and low-
quality evidence is retained and exposed as diagnostics.

The dispatcher publishes only indexing-run IDs. Delivery is replay safe: chunk rows are
rebuilt under the same inactive run, embeddings persist by deterministic chunk index,
batches commit progress, cancellation is checked between batches, and activation is a
final transaction. Safe audit/log fields are IDs, hashes, counts, durations, states,
and error codes. Raw queries, evidence, filenames, credentials, tokens, and vectors are
not diagnostics or logs.

## API

- `POST /document-versions/{id}/index` — editor only; queues or reuses a run.
- `GET /document-versions/{id}/indexing-status` — viewer, reviewer, or editor.
- `POST /projects/{id}/retrieval/lexical` — independent PostgreSQL FTS.
- `POST /projects/{id}/retrieval/dense` — required `exact` or `hnsw` mode.

Retrieval permits top-k 1–50 and optional authorized version IDs. Empty/blank,
over-2,000-character, invalid top-k, cross-project, and inaccessible filters fail
safely. Responses contain evidence, bounded context, method-specific raw scores,
location/quality provenance, model/configuration identity, and latency; they omit raw
vectors, storage keys, model files, and inaccessible tenant IDs. Retrieval-run storage
uses a query SHA-256, never the raw query.

## Development evaluation

After building the worker image, run from the repository root. The bind mount is
writable only so the machine-readable reports can be regenerated in
`evaluation/p06/`; model inference remains offline and uses the immutable artifact
packaged in the image:

```powershell
docker compose run --rm -T -v "C:\Projects\evidenceOS:/work" -w /work worker python scripts/p06_benchmark.py --model-path /app/models/bge-base-en-v1.5-a5beb1e
docker compose run --rm -T -v "C:\Projects\evidenceOS:/work" -w /work worker python scripts/p06_vector_benchmark.py
```

The fixture declares relevance before ranking and contains 28 English synthetic
queries: 25 answerable and 3 unanswerable. It covers exact terms, paraphrases,
acronyms, numbers, tables, PDF/DOCX-like locations, OCR, distractors, semantic cases,
and missing evidence. Recall@k is the fraction of answerable queries with at least one
accepted evidence ID in the first k; MRR is mean reciprocal rank of the first accepted
hit. Source/location accuracy requires the rank-1 accepted ID's declared source and
location. Unanswerable cases are reported separately and never credited for returning
an unrelated hit.

Measured development results in `evaluation/p06/results.json`:

| Baseline | R@1 | R@3 | R@5 | MRR | source/location |
|---|---:|---:|---:|---:|---:|
| PostgreSQL FTS cover density | 0.32 | 0.32 | 0.32 | 0.32 | 0.32 |
| Exact BGE cosine | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

All dense searches returned five results, including every unanswerable query; that is
not refusal success. Median/p95 BGE query embedding latency was 22.19/26.12 ms. Corpus
embedding was 64.16 chunks/s for 28 short chunks; token min/median/p95/max was
9/11/17/17. The fixed-token comparator and structure-aware representation both reached
R@5 0.32 because the synthetic sources are already atomic, so this fixture demonstrates
no structural quality gain.

The isolated 3,000-vector pgvector 0.8.6 scale check used 1,500 rows per tenant. HNSW
R@10 relative to exact was 1.00, exact/HNSW latency was 7.56/2.68 ms, the plan used the
HNSW index with the tenant predicate intact, and relation/index size was
25,100,288/12,410,880 bytes. These are one-machine development measurements, not
production capacity claims.

The final worker smoke test loaded the pinned revision offline, produced a normalized
768-dimensional vector in 7.28 seconds including process/model startup, and measured
762.9 MiB peak RSS for that one-off Python process. The packaged model directory is
438,772,084 bytes; its 437,951,328-byte `model.safetensors` file has SHA-256
`0d4db737f56aaea90796b5a8d219de0eee958295a575c611f6b417ad340151da`.

## Limitations

The benchmark is small, synthetic, development-only, and English-only. PostgreSQL FTS
is not true BM25. BGE has not been validated for German. HNSW is approximate and
tenant filtering can affect recall. No fusion, reranking, rewriting, decomposition,
LLM generation, or real-world medical/regulatory accuracy claim is present.
