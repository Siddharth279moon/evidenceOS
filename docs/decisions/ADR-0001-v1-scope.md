# ADR-0001: EvidenceOS v1 scope and clean-room boundary

- Status: Accepted
- Date: 2026-08-31
- Approval date: 2026-08-31
- Decision owners: EvidenceOS repository owner

## Context

EvidenceOS needs a portfolio-sized boundary that demonstrates ingestion, retrieval,
grounded generation, structured requirement review, security, evaluation,
observability, and deployment without depending on confidential work. Starting code
before this boundary is approved would make later evaluation and provenance difficult
to audit.

## Decision

Adopt the v1 boundary in `docs/product-scope.md` and the contribution rules in
`docs/clean-room-policy.md`.

EvidenceOS v1 will:

- ingest only PDF and DOCX technical documents;
- accept only public, appropriately licensed, synthetic, or explicitly authorized
  data recorded in the dataset manifest;
- preserve immutable versions and exact evidence provenance;
- combine PostgreSQL lexical and dense retrieval with rank fusion and bounded
  reranking;
- produce typed, evidence-cited outputs with refusal when evidence is insufficient;
- keep structured requirement decisions subject to immutable human review;
- evaluate development and held-out cases separately using deterministic metrics;
- enforce tenant isolation and deletion propagation as critical invariants; and
- target one reproducible local environment and one AWS staging deployment.

The explicit non-goals in `docs/product-scope.md` are part of this decision. Model
selection, application implementation, database design, and cloud-account creation
are not decided or performed in P00.

## Consequences

- Synthetic fixtures can cover adversarial and multilingual cases without exposing
  private data, but they will not alone establish performance on real-world variety.
- Restricting formats and cloud scope increases the chance of completing and
  evaluating the end-to-end system.
- Evidence and review requirements add implementation work but make claims auditable.
- Held-out isolation prevents repeated tuning on final answers and may expose lower,
  more credible scores.
- Any later scope expansion requires measured justification and a new ADR; it cannot
  be smuggled into a phase implementation.

## Alternatives considered

- **Reuse private work artifacts:** rejected because permission, confidentiality, and
  independent provenance cannot be demonstrated.
- **Build a broad multi-format chatbot:** rejected because breadth would weaken
  provenance, failure handling, and measurable evaluation.
- **Implement autonomous external actions:** deferred because they expand safety and
  authorization risks without being necessary for v1 evidence review.
- **Use only synthetic data forever:** rejected as a release strategy; later phases
  should add manifest-verified public documents, while retaining synthetic security
  and edge cases.

## Approval

The EvidenceOS repository owner explicitly approved the v1 scope, clean-room
boundary, and this ADR on 2026-08-31. The approval is recorded in the P00 completion
evidence.
