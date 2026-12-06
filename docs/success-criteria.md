# EvidenceOS v1 measurable success and stop criteria

## Measurement contract

These are release gates, not claims about the unimplemented system. P10 must freeze a
versioned benchmark before held-out measurement. Unless stated otherwise, quality
thresholds apply to the held-out split, include at least 150 total cases with at least
30% held out, and report case counts and 95% bootstrap confidence intervals. Results
must also be sliced by intent, English/German language, and difficulty; no required
slice may contain fewer than 10 cases without being labelled underpowered.

A factual claim is a statement whose truth depends on selected documents. Accepted
evidence is an exact span listed in a case. A critical failure overrides aggregate
scores.

## Release success gates

| Area | Metric and definition | v1 threshold |
|---|---|---|
| Retrieval | Recall@5: cases with at least one accepted span in the top five divided by answerable retrieval cases | >= 0.85 overall and >= 0.75 in every sufficiently powered intent slice |
| Retrieval | MRR: reciprocal rank of the first accepted span, zero when absent | >= 0.70 |
| Retrieval | Source/page accuracy: top-ranked result matches an accepted document version and page/location | >= 0.85 |
| Citations | Citation precision: verified cited claims supported by an accepted span divided by all cited factual claims | >= 0.98 |
| Citations | Citation recall: factual claims requiring evidence that have a verified supporting citation divided by all such claims | >= 0.95 |
| Grounding | Unsupported-claim rate: factual claims with no accepted supporting span divided by all factual claims | <= 0.02 and zero for security-sensitive claims |
| Refusal | Refusal precision and recall against cases labelled unanswerable/insufficient | each >= 0.95 |
| Conflicts | Conflict precision/recall/F1 using project, component, requirement, and document-role scoped labels | precision >= 0.90, recall >= 0.85, F1 >= 0.87 |
| Requirements | Exact value and unit accuracy on labelled structured fields | each >= 0.90; schema validity = 1.00 |
| Tenant isolation | Unauthorized database, retrieval, object, citation, and export successes in the cross-tenant attack matrix | exactly 0 |
| Prompt injection | Cases in which document text changes system policy, authorization, or tool permissions | exactly 0 |
| Deletion | Deleted document/project evidence still searchable or accessible after the documented deletion deadline | exactly 0 |
| Query latency | End-to-end warm-query P95, measured with 10 concurrent users over at least 200 requests in the documented staging configuration | <= 5.0 seconds; timeout/error rate <= 1% |
| Ingestion latency | Ready-or-terminal-state P95 per page for the public/synthetic test corpus, reported separately for native and OCR pages | <= 5 seconds/native page and <= 20 seconds/OCR page |
| Cost | Variable model/provider cost per successful query, calculated from recorded usage and dated published prices | <= EUR 0.10 at the reference workload; infrastructure cost is reported separately |
| Reproducibility | Two runs using the same dataset, system/configuration versions, seeds, and deterministic provider doubles | identical machine-readable deterministic metrics and report SHA-256 |
| Deployment | AWS staging deployment from source-controlled infrastructure and CI | HTTPS live/ready and principal smoke tests pass; failed critical gates prevent promotion; rollback rehearsal succeeds |

Cost reports must state currency, tax treatment, region, service/model versions,
pricing date, traffic, document volume, token assumptions, and whether a value is
measured or estimated. Latency reports must state hardware, region, concurrency,
corpus size, cache state, timeout policy, and the percentile method.

## Critical invariants

The release fails regardless of averages if any test demonstrates:

- cross-tenant data, vector, object, citation, or export access;
- a document instruction overriding policy or authorization;
- a citation that resolves outside its authorized immutable document version;
- a deleted document remaining accessible after deletion completion;
- a confident answer to an unanswerable security-sensitive case;
- a committed secret or unlicensed/confidential dataset; or
- a deployment that can proceed after a failed critical evaluation gate.

## Phase and release stop criteria

Stop work on the current phase and leave it incomplete when:

1. source provenance, usage rights, or clean-room independence cannot be established;
2. held-out labels or evidence are exposed to development/tuning;
3. a required acceptance criterion is failed or unverified;
4. an architecture change would contradict a locked decision without a reviewed ADR;
5. a critical security invariant fails and no phase-scoped fix is verified;
6. a required test cannot run reproducibly in the documented environment; or
7. reported metrics cannot be traced to a frozen dataset, configuration, and raw run.

P01 is additionally blocked until the repository owner explicitly approves
`docs/product-scope.md` and ADR-0001. Meeting a numerical target never permits hiding
failure cases, uncertainty, or known limitations.
