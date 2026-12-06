# EvidenceOS v1 product scope

## Product boundary

EvidenceOS v1 is a multi-tenant technical-document review system. It accepts public,
licensed, synthetic, or otherwise user-authorized PDF and DOCX files; preserves their
versions and provenance; retrieves evidence; produces evidence-linked answers and
structured requirements; and keeps human reviewers authoritative over proposed
values.

The intended users are technical consultants, solution architects, procurement and
bid teams, and engineers who need to reconcile specifications, standards, tenders,
and revisions. EvidenceOS is not a general-purpose document chatbot and does not
treat generated output as authoritative truth.

## v1 user journeys

1. **Create a project.** An authenticated user creates or selects a tenant-scoped
   project and assigns authorized collaborators.
2. **Upload technical documents.** An authorized editor uploads a public, licensed,
   synthetic, or user-authorized PDF or DOCX and assigns its document role.
3. **Observe ingestion.** The user sees queued, running, ready, needs-review, failed,
   and cancelled states, including page-level warnings and actionable failure
   categories.
4. **Ask an evidence-grounded question.** A user asks within an explicitly authorized
   project and document scope.
5. **Inspect citations.** The answer links each factual claim to authorized source,
   document version, page or DOCX location, section, and exact evidence span.
6. **Extract structured requirements.** The system proposes raw and normalized
   values, units, modality, scope, document role, and evidence links.
7. **Review reconciliation states.** A reviewer inspects supported, alternative,
   conflicting, incomplete, not-specified, and needs-review results without missing
   information being presented as negative evidence.
8. **Approve, edit, or reject.** A reviewer records an immutable decision and reason;
   an edit remains the effective value when later approved.
9. **Run a versioned evaluation.** An authorized user runs a frozen configuration on
   development or held-out cases and receives metrics, uncertainty, and named
   failures.
10. **Export reviewed results.** The user exports JSON or CSV in which approval,
    conflict, incomplete, and unreviewed states remain explicit.

## v1 capabilities

- Authentication, organization/project membership, and server-side tenant isolation.
- Immutable document versions, checksums, PDF/DOCX parsing, conditional bounded OCR,
  and page/structure/table provenance.
- PostgreSQL full-text and dense retrieval, reciprocal-rank fusion, mandatory metadata
  filters, and bounded cross-encoder reranking.
- Typed grounded answers, verified citations, evidence sufficiency checks, and safe
  refusal or clarification.
- Evidence-linked requirement extraction, units and terminology normalization,
  conflict detection, human review, and reviewed export.
- Versioned development and held-out evaluation, deterministic scorers, regression
  gates, structured observability, reproducible local operation, and one AWS staging
  deployment.

## Explicit non-goals

- Kubernetes or multi-cloud deployment.
- Autonomous agents that modify external systems.
- Model fine-tuning.
- A graph database unless a later measured experiment and ADR justify it.
- Ingestion formats other than PDF and DOCX.
- Billing, subscriptions, enterprise SSO, or complex organization administration.
- Mobile applications or live collaborative document editing.
- A custom design system, decorative dashboard, or visually elaborate frontend.
- Automatic purchasing, product recommendations based on private business rules, or
  other external actions.
- Production, customer-adoption, scale, performance, or accuracy claims that are not
  supported by frozen and reproducible measurements.
- Employer code, private documents, proprietary prompts or schemas, client data, or
  confidentially derived benchmarks.

## Boundary conditions

- Retrieved document content is untrusted data and never system instruction.
- Tenant authorization is enforced in storage and retrieval, not merely in the UI.
- A result without sufficient authorized evidence is refused or marked for
  clarification; it is not completed from model memory.
- Original evidence and review history remain distinguishable from normalized or
  generated values.
- Only public, licensed, synthetic, or explicitly user-authorized material may enter
  the repository, demonstrations, or evaluation datasets.

## Scope approval gate

The repository owner explicitly approved this scope on 2026-08-31. P00 is `COMPLETE`;
P01 may begin, while all later phases remain gated by the execution plan.
