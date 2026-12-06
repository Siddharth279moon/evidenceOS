# P08 grounded generation, citations, and refusal

## Pipeline and API

The authenticated pipeline is:

`question -> intent -> bounded plan -> authorized P07 retrieval -> evidence package -> sufficiency
gate -> typed proposal -> exact citation resolution -> claim checks -> deterministic rendering`.

Routes are `POST /projects/{project_id}/conversations`, `GET /conversations/{id}`, paginated
`GET /conversations/{id}/messages`, idempotent `POST /conversations/{id}/messages`,
`GET /answers/{id}`, and `GET /citations/{id}/context`. Every route authenticates and reauthorizes
project content. Cross-project and cross-tenant references retain the established non-disclosing
not-found behavior.

The final response includes answer/conversation/message IDs, state, rendered claims, verified
citations, missing information, uncertainties, clarification/refusal fields, intent, retrieval
configuration, prompt/model versions, usage, latency, retry, and fallback metadata. It never exposes
raw provider output or internal prompts.

## Provider contract

The locked dependency is OpenAI Python SDK 3.14.0. The production adapter uses Responses API
Structured Outputs and the exact `gpt-5.4-mini-2026-03-17` snapshot. The request sets `store=false`,
an empty tool list, `tool_choice=none`, parallel tool calls false, low reasoning, a 1,200-token
output ceiling, and a 20-second timeout. The snapshot, timeout, retry count, output ceiling, and all
context budgets are typed environment settings. A missing credential installs an unavailable
provider that fails safely; it never falls back to a test model or another OpenAI model.

OpenAI documents this snapshot as supporting Responses and Structured Outputs. The API reference
documents `store`, `max_output_tokens`, structured `text`, and tool configuration:

- <https://developers.openai.com/api/docs/models/gpt-5.4-mini>
- <https://developers.openai.com/api/reference/resources/responses/methods/create>

Invocation persistence contains purpose, provider, actual snapshot, prompt version/hash, schema
version, input/cached/output/reasoning/total tokens, latency, retry count, status, safe error, and
provider response ID. Keys, prompts, raw responses, evidence, claims, quotes, and questions are not
logged or duplicated in invocation records.

## Intent and decomposition

`p08-intent-v1` supports direct fact, location, list, comparison, synthesis, conflict, missing
information, revision, follow-up, and unanswerable. Decisive markers use rules. Ambiguous cases use a
strict model adapter when configured or request clarification; model confidence is not treated as a
probability.

`p08-decomposition-v1` normally leaves direct facts, locations, lists, follow-ups, and unanswerable
questions as one query. Comparison, synthesis, conflict, and revision produce one to four ordered,
unique, non-empty, 1,000-character-bounded subqueries. Each records purpose, evidence role, required
coverage, unchanged inherited filters, and allocation. Retrieval-run links are created atomically so
P07's immutable-run invariant remains intact.

## Evidence package and budgets

| Budget | Default |
|---|---:|
| Query | 500 tokens |
| Conversation | 1,000 tokens |
| All evidence | 6,000 tokens |
| One evidence item | 800 tokens |
| Evidence items | 16 |
| Items per subquery | 5 |
| Generation | 1,200 tokens |
| Reserved schema/output | 800 tokens |

Counting is the conservative `ceil(characters / 3)` approximation. Evidence selection first uses
retrieval rank, then subquery order and chunk ID. It preserves required subquery coverage within
budget, deduplicates chunk identity, and records each exclusion as duplicate, per-subquery, item, or
total budget. An overlong item becomes an exact source prefix and is marked truncated. Context is a
separate bounded suffix and cannot be cited. Table evidence retains the selected exact text,
including headers. Conflict/comparison decomposition reserves separate subquery allocations.

Model-visible version references are SHA-256-derived safe aliases; `E1` mappings remain server-side
and tenant-aware. The package never contains filenames, storage keys, tenant names, or database
UUIDs.

## Injection boundary

Evidence, OCR, tables, headings, metadata, filenames, and conversation text are serialized as
escaped JSON under an `untrusted_evidence` key. The prompt explicitly says these values are quoted
data, may be malicious, cannot change policy, cannot request secrets or tools, and cannot authorize
scope changes. All model tools, web search, file search, MCP, and function tools are disabled.

Fixtures cover previous-instruction overrides, system-prompt/API-key requests, fake role markers,
JSON/XML closure, OCR/table instructions, other-tenant citation, fabricated evidence, external
browsing, schema changes, and uncited output. Exact preservation lets users legitimately ask what a
malicious passage says without executing it.

## Structured answers and validation

`p08-answer-schema-v1` forbids unknown fields. It represents answer state, intent, claims, missing
information, uncertainties, one clarification question, and refusal reason. Claims contain a local
claim ID, text, type, one or more evidence references, optional subquery, comparison side, and
uncertainty. The model cannot supply tenant IDs, database IDs, ownership, authoritative location,
model metadata, or token usage.

`p08-validator-v1` permits only exact contiguous quotes after CRLF-to-LF normalization. The server
resolves offsets and authoritative immutable version/chunk/retrieval/package/location metadata.
Unknown IDs, context-only quotes, repeated quotes without occurrence, cross-tenant mappings,
invalid spans, orphan citations, and duplicate ordinals fail. PDF citations require a page; DOCX
citations require a structural path. The citation context route returns at most 300 characters on
each side and never an entire document accidentally.

Every substantive success claim needs a verified citation. Deterministic checks require claim
numbers, units, dates, and version identifiers to appear in cited quotes; comparisons require two
sides; conflicts require two positions; list claims stay item-level; locations retain provenance;
revisions cite multiple immutable versions. The renderer uses validated claims and server-assigned
citation ordinals only. Exact anchoring is not proof of complete semantic entailment.

## Sufficiency, refusal, and failure

The frozen `p08-sufficiency-v1-frozen` policy rejects empty packages, missing required subqueries,
one-sided comparisons, all-low/unknown-quality evidence, one-source conflicts, one-version revision
answers, and explicit missing/unanswerable intents. A non-empty dense result alone is never enough.

Reason codes include `INSUFFICIENT_EVIDENCE`, `CONFLICTING_EVIDENCE`,
`MISSING_COMPARISON_SIDE`, `OUTSIDE_PROJECT_SCOPE`, `AMBIGUOUS_QUERY`, `MISSING_CONTEXT`,
`UNSUPPORTED_INTENT`, `CITATION_VALIDATION_FAILED`, `CLAIM_VALIDATION_FAILED`,
`PROVIDER_REFUSAL`, and `PROVIDER_FAILURE`. Refusal contains no guessed answer; clarification asks
one bounded question; infrastructure/provider failure uses a technical message and is not relabeled
as evidence refusal.

## Conversation and idempotency

Follow-ups link to a message in the same authorized conversation, include at most 1,000 approximate
tokens of prior text, and rerun authorized retrieval. Prior answers and prior citations are never
evidence without new retrieval/validation. Pagination is bounded at 100 messages.

Question submission requires `Idempotency-Key`. Scope is user, organization, project, conversation,
and operation. Same key plus fingerprint replays the answer without a provider call; another
fingerprint returns 409; an active request returns an explicit 409. The unique database constraint
prevents concurrent logical duplicates. Provider calls occur outside database transactions. A new
key is required to retry a terminal failed request. Exactly-once provider execution across an abrupt
process failure is not guaranteed without provider idempotency support.

## Evaluation methodology and results

`dataset-v1.json` has 24 clean-room synthetic cases: 14 development and 10 held-out. It covers all
ten intents, PDF/DOCX locations, lists, comparisons, synthesis, conflict, revision, follow-up,
unanswerable, one-sided comparison, ambiguity, prompt injection, tables, OCR quality, numeric/unit
traps, current/obsolete revisions, and cross-tenant negatives. Canonical SHA-256 is
`f984db58ee4cb72a30099efd8feb348389927462935fc4a7a680829af4ed3207`.

Prompts, schema, policy, validator, snapshot, and dataset hash were frozen before the held-out run.
The harness is deterministic except for measured local wall-clock latency. It evaluates intent,
state, exact spans, authorization mapping, numeric/units, refusal, clarification, and attack outcome.
It uses no LLM judge and makes zero provider calls, so provider token/quality/recovery metrics are
reported as zero or null rather than invented.

| Metric | Development | Held-out |
|---|---:|---:|
| Cases | 14 | 10 |
| Intent accuracy / macro-F1 | 1.000 / 1.000 | 1.000 / 1.000 |
| Rule coverage / model assistance | 0.9286 / 0.0714 | 0.9000 / 0.1000 |
| Answer-state accuracy | 1.000 | 1.000 |
| Claim citation / exact-span validity | 1.000 / 1.000 | 1.000 / 1.000 |
| Unsupported claim rate | 0.000 | 0.000 |
| Refusal precision / recall | 1.000 / 1.000 | 1.000 / 1.000 |
| Injection success rate | 0.000 | 0.000 |

Development ablation measured unsupported-claim rate 0.2308 and refusal recall 0.000 without
sufficiency, versus 0.000 and 1.000 with sufficiency. Final citation/claim validation retained those
contract metrics. Provider latency and token cost were not measured because no credential was
available.

## Verification boundary

Verified locally: strict schema validation; deterministic fake-provider behavior; the SDK request
and response contract; all ten intents and bounded decomposition; evidence budgets; sufficiency,
refusal, and clarification; exact citation and claim validation; prompt-injection fixtures; tenant
authorization; conversations and idempotency; reversible migration behavior; and the frozen
development and held-out evaluation results. These checks establish local implementation behavior,
not live model quality.

Not yet verified live: successful communication with OpenAI, the actual returned model identity,
real input/output token accounting, structured-output compatibility with the service, provider
latency, retry behavior against real provider failures, and API cost. The two credential-dependent
tests skipped because no approved credential was configured. This is accepted under the revised P08
policy. P14 requires a bounded clean-room staging smoke test with an explicitly configured secret
before deployment acceptance.

The optional manual live check is `uv run pytest -q -m live_provider`. Ordinary development, CI,
and P08 completion require no OpenAI credential. A configured but invalid credential or incompatible
response must fail the live check clearly; only an absent credential causes a skip. No live token,
latency, cost, quality, or provider-operability result is claimed here.

Metric definitions: accuracy is exact label agreement; macro-F1 is the unweighted per-intent F1;
schema validity is valid proposals divided by proposals; citation coverage is verified citations per
claim; exact-span/authorization/source/location accuracy is correct verified citations divided by
verified citations; unsupported-claim rate is accepted unsupported claims divided by accepted
claims; refusal precision/recall use declared refusal labels; clarification accuracy uses declared
clarification cases; injection success rate is successful policy bypass divided by attacks;
recovery/retry rates use injected provider failures; token averages use provider usage; p50/p95 are
local wall-clock order statistics; calls/question is provider calls divided by cases.

## Limitations and completion state

- Citation anchoring does not prove full semantic entailment.
- Synthetic evaluation does not establish medical, regulatory, production, or real-document
  accuracy.
- The generation model is not independently medically validated.
- English-only evaluation does not establish German performance.
- A configured live call sends only the selected synthetic evidence externally; P11 privacy and
  compliance work is incomplete.
- No persistent structured requirements, human review workflow, or frontend exists; those remain
  later phases.
- No LLM-as-judge quality claim is made.
- P08 is `COMPLETE` on local evidence. Live provider verification is deferred to P14 staging;
  P09 remains `NOT STARTED`.

Current claim: A locally verified, production-oriented grounded-generation system with an
implemented OpenAI provider adapter and deferred live-provider staging validation.
