# ADR-0006: Versioned, tenant-scoped retrieval baselines

- Status: Accepted
- Date: 2026-09-02

## Context

P06 needs independently measurable lexical and dense retrieval over the active P05
evidence. A vector attached only to a document version cannot identify the extraction,
chunker, model, or index configuration that produced it, and stale evidence must never
be searched after extraction reprocessing.

## Decision

Each build has an immutable indexing-run context tied by composite tenant foreign keys
to one immutable document version and its active extraction run. Its lifecycle is
`queued -> chunking -> embedding -> indexing -> ready`; failures, cancellation, and
superseded extraction produce inactive `failed`, `cancelled`, or `stale` runs. A partial
run is never active, and a partial unique index permits only one active run per version.
P05 activation durably creates a P06 outbox row. Explicit editor reindex requests reuse
an unchanged active/ongoing run and create a new run when configuration changes.

The structure-aware chunker preserves PDF pages, DOCX structural/heading paths, list
types, and table boundaries. Compatible adjacent blocks may combine. Oversized evidence
uses paragraph, sentence, then bounded overlapping token windows. Tables split on rows;
repeated headers are bounded synthetic context, not citable evidence. Every block,
table, and cell contribution has a normalized database provenance row with source and
chunk spans. Canonical hashes exclude IDs and timestamps.

The real local provider is `BAAI/bge-base-en-v1.5` at immutable revision
`a5beb1e3e68b9ab74eb54cfd186867f64f240e1a` (MIT). It emits 768-dimensional vectors,
has a 512-token limit, uses the model-configured CLS pooling module, and unit-normalizes
outputs. Queries prepend `Represent this sentence for searching relevant passages: `;
documents have no prefix. The tokenizer and model artifact share the same revision.
The runtime image prepares the artifact during build and sets Hugging Face and
Transformers offline modes. `sentence-transformers==6.0.1`, `transformers==5.16.1`,
and `torch==2.13.0` are locked. A SHA-256 projection provider is deterministic and
non-semantic and is restricted to correctness/failure tests.

The downloaded source safetensors artifact is 437,955,512 bytes with SHA-256
`c7c1988aae201f80cf91a5dbbd5866409503b89dcaba877ca6dba7dd0a5167d7`;
the complete cached snapshot is 439,000,843 bytes. Its 109,482,240 float32 parameters
occupy 437,928,960 bytes before tokenizer, interpreter, activation, and batch overhead.
The image build's `save_pretrained` output is 437,951,328 bytes with SHA-256
`0d4db737f56aaea90796b5a8d219de0eee958295a575c611f6b417ad340151da`;
the complete packaged model directory is 438,772,084 bytes.

Lexical retrieval is accurately named the PostgreSQL full-text cover-density baseline.
It uses English `websearch_to_tsquery`, a GIN `tsvector`, bounded context weight A,
evidence weight B, and `ts_rank_cd(..., 32)`. Its score is not BM25 or a probability.
Dense retrieval uses normalized vectors and cosine distance (`<=>`), returning both
distance and derived similarity. Exact mode disables index/bitmap scans locally; HNSW
uses `vector_cosine_ops`, request-local `ef_search=100`, and pgvector 0.8 iterative
`strict_order`. Organization/project, active-index, and active-extraction predicates
are inside both SQL statements. Scores from the two methods are never compared or
fused.

## Consequences

Reprocessing first marks the old index stale. Retrieval returns an explicit unavailable
state when no active index matches active extraction. Deletion and invalidation hooks
exist, while full retention/deletion operations remain P11 work. Approximate filtering
can reduce HNSW recall, so exact search remains the reference. The P06 benchmark is a
small synthetic English development set, not held-out evidence and not proof of
medical, regulatory, German, multilingual, or real-world accuracy. Fusion, reranking,
query decomposition, and generation remain out of scope.
