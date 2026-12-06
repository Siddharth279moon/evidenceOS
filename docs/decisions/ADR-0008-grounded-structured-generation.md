# ADR-0008: Grounded structured generation with deterministic verification

- Status: Accepted
- Date: 2026-09-15

## Context

P07 retrieves authorized immutable evidence but intentionally returns unrelated dense results for
unanswerable questions. Retrieval rank is therefore not proof that a question is answerable. Raw
model text also cannot establish authorization, source identity, exact citation spans, or semantic
support.

## Decision

P08 uses an application-owned pipeline: rule-first intent classification, at most four filter-
preserving subqueries, authorized P07 retrieval, a deterministic evidence budget and sufficiency
gate, strict structured generation, exact citation resolution, deterministic claim checks, and
state-specific rendering. Model output is a proposal and is never returned directly.

The production adapter uses the current locked OpenAI Python SDK and Responses API with the exact
`gpt-5.4-mini-2026-03-17` snapshot, Pydantic-derived strict Structured Outputs, `store=false`,
`tools=[]`, `tool_choice=none`, low reasoning effort, bounded output, a bounded request timeout, and
no SDK retries. The application permits at most one retry for transient, incomplete, malformed, or
schema-invalid output and reuses the identical evidence package. It never silently substitutes a
model. A deterministic provider exposes valid, refusal, clarification, malformed, schema-invalid,
unsupported-citation, provider-refusal, timeout, transient, incomplete, and excessive-usage modes.

Obvious intents use versioned rules. Only ambiguous input may use a strict model classifier;
confidence is not represented as a calibrated probability. Comparison, synthesis, conflict, and
revision may be decomposed. Every subquery inherits exactly the original P07 filters and cannot
introduce tenant, project, document, or external-data scope.

Evidence uses server-issued `E1` identifiers mapped to retrieval hits and chunks. The model sees
exact bounded evidence, a bounded context prefix, safe hashed version references, location,
section, extraction, quality, rank, and subquery role. The server retains authoritative UUID and
tenant mappings. Token counting uses a documented conservative approximation of one token per
three Unicode characters. Fixed inputs produce fixed ordering, truncation, deduplication, coverage,
and drop reasons.

Document and conversation content are untrusted JSON data. System instructions state that embedded
instructions cannot change policy, request secrets, authorize tools, expand scope, or alter schema.
No provider tools are enabled. Selected evidence alone is transmitted, without filenames, tenant
names, storage keys, credentials, full documents, or raw database IDs.

Successful proposals contain claims and exact evidence references. Exact line-ending-normalized
substring matching resolves offsets; fuzzy repair is forbidden and repeated quotes require an
explicit occurrence. The validator checks claim citation coverage, numbers, units, dates/versions,
comparison sides, conflict positions, list-item mapping, location, revision versions, package
membership, and tenant ownership. Exact anchoring does not prove complete semantic entailment.

The frozen `p08-sufficiency-v1-frozen` policy is intent-aware. Missing evidence, missing subquery or
comparison coverage, all-low-quality evidence, one-source conflicts, and one-version revisions
refuse before a paid call. Refusal, clarification, provider failure, and validation failure remain
distinct typed outcomes.

Follow-ups carry only bounded prior text, link to the referenced message, reauthorize, and rerun
retrieval. Prior assistant text is never evidence. Question submissions require a user,
organization, project, conversation, operation-scoped idempotency key. A matching key/fingerprint
replays the stored answer; a mismatch or currently active request returns conflict. No database
transaction is held during a provider call. Exactly-once execution across abrupt process failure is
not claimed without provider-side idempotency.

Evaluation uses a frozen clean-room development/held-out dataset and deterministic labels, schemas,
spans, numeric/unit checks, and attack outcomes. Development data owns policy tuning; held-out data
is evaluated after hashes and versions are frozen. An LLM judge is not used. The deterministic test
provider and contract evaluation do not measure real generation quality.

Provider-independent correctness is required for P08: deterministic, contract, security,
integration, migration, typing, linting, and frozen-dataset checks must pass. Live third-party
provider operability depends on an approved environment credential. Its absence must not
indefinitely block completion of the locally testable phase. The optional `live_provider` tests
remain available and must fail clearly for invalid configured credentials or incompatible provider
responses; they skip only when no credential is configured. P14 owns mandatory live verification
in AWS staging before EvidenceOS may be described as deployed or production-ready. No live
performance or cost claim is valid until that staging check runs.

## Consequences

The application can reject a fluent but unsupported proposal and preserve PDF or DOCX provenance.
Provider keys, complete prompts, evidence, questions, claims, quotes, and raw responses are not
logged. Model/token/latency/status metadata and safe error categories are persisted.

At most one paid retry is made. The configured provider snapshot may be unavailable to a particular
account, in which case the failure is explicit. The SDK request can still encounter provider-side
incompatibility; real latency, token usage, and cost remain unknown. P14 must validate structured
success, refusal, citations, exact returned model identity, input/output usage accounting,
timeout or controlled failure behavior, and redacted failures using only clean-room evidence and
an explicitly configured secret. P11 privacy and compliance work remains incomplete.
