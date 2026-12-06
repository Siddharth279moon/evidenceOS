# EvidenceOS data model through P09

P02 establishes 24 domain tables and P03 adds 3 security tables, for 27 total. Every project-scoped row repeats
`organization_id` and `project_id`; composite foreign keys make mismatched ancestry a
database error and support direct tenant-filter indexes.

```mermaid
flowchart LR
  User --> OrgMembership --> Organization --> Project --> ProjectMembership
  User --> PasswordCredential
  User --> AuthenticationSession
  User --> SecurityAuditEvent
  Project --> Document --> DocumentVersion --> Page --> Chunk
  DocumentVersion --> IngestionJob
  DocumentVersion --> Requirement --> RequirementEvidence
  Requirement --> RequirementConflict
  Requirement --> ReviewEvent
  Project --> Conversation --> Message --> Answer --> Citation
  Message --> RetrievalRun --> RetrievalHit
  Project --> EvaluationDataset --> EvaluationCase
  EvaluationDataset --> EvaluationRun --> EvaluationResult
  Message --> AnswerRequest --> QueryPlanRecord --> QuerySubquery
  AnswerRequest --> EvidencePackageRecord --> EvidencePackageItem
  AnswerRequest --> ModelInvocation
  Answer --> AnswerClaim --> ClaimCitation --> Citation
  AnswerRequest --> AnswerValidationResult
```

## Storage contracts

- IDs are native UUIDs; timestamps are timezone-aware PostgreSQL timestamps.
- Native enums store stable lowercase values for roles, lifecycles, review actions,
  retrieval modes, answer states, and evaluation outcomes/failures.
- `chunks.embedding` is nullable `vector(768)` with a cosine HNSW index. The dimension
  constant lives in `persistence/vector.py`; P06 must produce compatible vectors.
- JSONB is limited to variable metadata, normalized values, frozen configurations,
  expected evaluation payloads, state snapshots, and metrics.
- Document-version identity and retrieval/evaluation inputs are protected by triggers.
  Review events reject updates and deletes.
- Repositories flush but never commit. The unit-of-work owns commit and rollback.
- Credentials are one-to-one with users. Authentication sessions are revocable and
  independently identified. Security audit events reject update and delete in PostgreSQL.
- P08 answer requests enforce scoped idempotency and link normalized query plans, subqueries,
  evidence-package mappings, model invocations, claims, citations, and validation decisions.
- Citations use exactly one location form: a nullable PDF page or a DOCX structural path. They link
  tenant-aware to immutable versions, chunks, retrieval hits, and evidence-package items.

## Migration and downgrade

`python scripts/tasks.py migrate` upgrades through the P03 revision. Run integration
tests against disposable PostgreSQL databases with `python scripts/tasks.py
test-integration` after starting PostgreSQL/pgvector, Redis, and MinIO.

Downgrading P03 to revision `d02bfae6ca68` drops credentials, sessions, and security
audit events. Downgrading further to `0001_repository_foundation` drops every P02
product table and its data,
then removes P02 enum types. It intentionally retains the `vector` extension because
the P01 readiness foundation expects it. Never run this downgrade against valuable
data; the automated cycle uses a randomly named disposable database.
# P09 evidence and review extension

`requirement_evidence` accepts exactly one PDF page ID or DOCX extraction block ID. DOCX rows
retain the structural path; tenant-scoped foreign keys and location checks protect both forms.
`projects.requirement_aliases_json` holds the bounded project-controlled terminology dictionary.
Requirement raw values and normalized quantities remain separate. Review-event rows remain
append-only; the effective state is replayed from their predecessor chain.
