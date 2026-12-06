# ADR-0007: Filtered RRF and process-isolated bounded reranking

- Status: Accepted
- Date: 2026-09-05

## Context

P06's 25 answerable development cases gave exact dense retrieval perfect scores. That
small synthetic fixture is saturated and cannot show a fusion or reranking benefit.
Lexical cover-density rank and cosine similarity also have unrelated scales, so adding
their raw values would be arbitrary.

## Decision

P07 provides independently runnable `lexical`, `dense`, `fused`, and
`fused_reranked` configurations. It applies a closed typed filter contract inside both
SQL candidate queries, after mandatory organization/project and active-run predicates
and before ordering or limit. Document roles come from the authoritative
document-version-document join. Document and version IDs are authorization checked;
mixed inaccessible IDs fail as not found. Empty lists, duplicates, unsupported
languages, contradictory document/version sets, page-number plus page-range, and an
explicitly DOCX-only page target are rejected. A section path means an ordered prefix.

Weighted reciprocal-rank fusion uses only component ranks:

`RRF(d) = w_lexical/(k + rank_lexical(d)) + w_dense/(k + rank_dense(d))`

Missing component terms contribute zero. Chunk ID is the deduplication identity;
ties use fused score, lexical rank, dense rank, then UUID. The frozen development grid
tested 108 combinations (`k` 10/30/60; weights 0.5/1/2; depth 10/20/30/50). The
predeclared selection rule chose `k=60`, equal weights, depth 10. The union is bounded
at 50 and the final response at `top_k` 1–50. Raw scores, ranks, RRF contributions,
fused score/rank, and provenance remain distinct; RRF values are not probabilities.

The optional reranker is `cross-encoder/ms-marco-MiniLM-L6-v2`, Apache-2.0, pinned at
model/tokenizer revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`. It runs on
CPU with sentence-transformers/torch and returns raw sequence-classification logits,
not confidence. Input is the query plus a separately bounded section prefix and exact
evidence text. Limits are 128 query, 64 context, 317 evidence, and 512 pair tokens;
token-aware head truncation is recorded. Defaults are 20 candidates (maximum 50),
batch 8, one service worker/concurrent request, and a two-second client timeout.

The model runs in a non-root, offline, Compose-internal service without a host port.
On timeout, unavailability, malformed/non-finite/partial/duplicate output, the caller
discards all reranker output and returns the unchanged fused order. It persists
`fallback_used`, a safe category, and attempt latency; there is no interactive retry.
Queries, evidence, context, vectors, filenames, and credentials are not logged.

Benchmark v2 was frozen and hashed before retrieval, with development and held-out
splits and predeclared labels, spans, filters, failure annotations, tuning grid, and
selection rule. The held-out rule rejects security/filter failures, prioritizes MRR and
Recall@3, rejects material location regression, requires fallback correctness, and
prefers the simpler pipeline when gain is below 0.02 or the paired interval includes
zero.

## Measured decision

On 21 answerable held-out cases, exact dense and fused both reached MRR 0.9524 and
Recall@3 1.0. Reranking reached MRR 0.9762 and Recall@3 1.0, improving one rank-1 case
and degrading none, but the paired bootstrap MRR interval was 0.0000 to 0.0714 and
therefore included zero. Reranking added 82.9/111.3 ms p50/p95; exact dense end-to-end
was 65.8/74.9 ms and fused-reranked was 145.4/183.6 ms in the final harness run. Fusion
did not improve dense. Under the
predeclared rule, exact dense remains the controlled-quality default and the existing
HNSW path remains the separately verified production-scale option. Fusion and
reranking remain explicit experimental configurations, not the default.

## Consequences

The real reranker cannot recover evidence absent from its 20-candidate input. It is
English-only and may improve or degrade individual cases. All four pipelines return
unrelated evidence for unanswerable input unless lexical matching yields no rows; P08,
not P07, owns answer sufficiency/refusal. The synthetic benchmark does not justify
medical, regulatory, German, multilingual, or real-world accuracy claims.
