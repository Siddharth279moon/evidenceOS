# P07 filtered fusion and reranking

## API and data flow

`POST /projects/{project_id}/retrieval/search` requires one of `lexical`, `dense`,
`fused`, or `fused_reranked`; exact/HNSW dense mode and `top_k` 1–50 are bounded. The
P06 lexical and dense routes remain compatibility adapters. Responses expose safe
filter, version, rank, score, latency, fallback, and evidence provenance diagnostics;
they never expose vectors, storage keys, service URLs, artifacts, raw exceptions, or
tenant identifiers. Storage retains SHA-256 of the query and leaves `query_text` null.

Filters support document IDs, version IDs, authoritative document roles, PDF pages or
a bounded range, ordered DOCX/PDF section prefix, native/OCR extraction method,
high/medium/low/unknown quality, and English. Omission means no restriction beyond the
mandatory route-derived project/tenant. Lists must contain 1–100 unique values. Project
and tenant are not request fields. Every applicable predicate is added to the lexical
and dense SQL before rank ordering and candidate limit, so excluded evidence cannot
enter fusion or the reranker.

RRF uses `sum(weight/(rank_constant + rank))`, selected at `k=60`, equal weights, and
component depth 10. Union maximum is 50. The reranker receives at most 20 fused
candidates by default (hard maximum 50), in batches of 8, with 128/64/317
query/context/evidence token budgets and a 512-token pair ceiling. Context is the
bounded section prefix; evidence remains exact and separately identifiable. Both RRF
and reranker scores are uncalibrated ranking values, not probabilities.

The dedicated service has one CPU worker and concurrency one, runs non-root, prepares
the immutable model during image build, loads offline, has live/readiness checks, and
has no public port. A real paused-container test produced a client `timeout` after
308.8 ms with a configured 250 ms boundary. All failed output is discarded; persisted
fallback returns the original fused order without partial mixing.

## Frozen benchmark v2

`evaluation/p07/benchmark-v2.json` contains 46 clean-room passages across 27 synthetic
documents and 60 cases: 36 development, 24 held-out, 54 answerable, and 6
unanswerable. It covers revisions, exact identifiers, paraphrases, acronyms, units,
tables, native/OCR, PDF/DOCX, roles, pages, sections, filters, hard negatives, and
unanswerable requests. Canonical SHA-256 is
`cdec37a4834f838e35f285b47e0e03ed2bbf2ab3fbf7d742a5133204c89ee9e5`.
The manifest also freezes corpus/label hashes, the complete 108-point development grid,
and the held-out decision rule. P06 fixture and results remain unchanged.

Development selected `k=60`, lexical/dense weights 1/1, and depth 10. Held-out exact
results (21 answerable; three unanswerable) were:

| Configuration | R@1 | R@3 | R@5 | MRR | nDCG@5 | Unanswerable non-empty |
|---|---:|---:|---:|---:|---:|---:|
| lexical | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| exact dense | 0.9048 | 1.0000 | 1.0000 | 0.9524 | 0.9665 | 1.0000 |
| fused | 0.9048 | 1.0000 | 1.0000 | 0.9524 | 0.9665 | 1.0000 |
| fused + reranked | 0.9524 | 1.0000 | 1.0000 | 0.9762 | 0.9696 | 1.0000 |

Lexical's zero held-out result is an honest consequence of PostgreSQL English FTS
requiring matching lexemes on deliberately paraphrased held-out queries; development
R@1 was 0.1563. Reranking improved one case, degraded zero, and could not solve
unanswerable behavior. Its MRR delta was 0.0243 with paired-bootstrap 95% interval
0.0000–0.0714, so evidence does not establish a non-noise improvement. Exact dense is
retained as default. Full per-intent, difficulty, source, role, extraction, table/prose,
filter, failure, and case-level results are machine-readable in the held-out report.

Measured real-model candidate-batch reranking latency was 82.9/111.3 ms p50/p95,
throughput was 84.2 candidates/s, candidate recall was 1.0, and cached startup was
0.211 s. End-to-end p50/p95 was 2.1/2.8 ms lexical, 65.8/74.9 ms exact dense,
67.3/77.7 ms fused, and 145.4/183.6 ms fused-reranked.
The internal one-pair service smoke was 60.4 ms. Its packaged artifact directory is
91,584,842 bytes and the warmed container used about 361.8 MiB. These are one-machine
development measurements, not production capacity guarantees.

## Failure taxonomy and limitations

Deterministic provenance-based classification covers wrong document,
wrong page/structure, broad-over-specific, table-context loss, unit/context mismatch,
semantic-over-lexical, metadata-filter error, no relevant evidence, candidate lost
before reranking, reranker demotion, unanswerable evidence, and no failure. Precedence
uses filter eligibility and intermediate candidate membership before final provenance;
it does not infer failure from vague text similarity.

P06's perfect dense development score was saturation, not real-world accuracy. P07 is
also synthetic and English-only; BGE and the cross-encoder are not validated for
German. Cross-encoders cannot recover missing candidates and fusion/reranking can harm
individual rankings. No query rewriting, decomposition, LLM call, grounded answer,
citation generation, requirement extraction, review workflow, or frontend work exists.
No real-world medical or regulatory accuracy claim is justified.
