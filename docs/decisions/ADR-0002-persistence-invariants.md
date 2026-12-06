# ADR-0002: Persistence invariants and transaction ownership

- Status: Accepted
- Date: 2026-09-01
- Decision owners: EvidenceOS repository owner and implementation maintainers

## Context

P02 must make tenant ownership, immutable evidence identity, vector shape, and
transaction behavior enforceable below the API layer. Later phases will add
authorization and processing behavior, but direct database writes must not be able to
silently cross tenants or rewrite audit/evidence identity.

## Decision

### Tenant keys

Every project-scoped table stores both `organization_id` and `project_id`. Composite
foreign keys propagate those keys through projects, documents, versions, evidence,
retrieval, answers, and evaluation records. This deliberate denormalization makes
tenant filters indexable and makes cross-tenant parent references fail as foreign-key
violations. Organization and project membership also use composite keys so project
members must first belong to the project's organization.

### Immutability

PostgreSQL triggers enforce document-version identity immutability, validated
document-version status transitions, append-only review events, and immutable
retrieval/evaluation case inputs. Repository APIs expose only operation-specific
status transitions and append operations; they expose no generic update method.

### Vector contract

Chunk embeddings use one discoverable `EMBEDDING_DIMENSION = 768` storage contract.
The column is nullable until P06 produces embeddings. P02 creates an HNSW index with
`vector_cosine_ops` because cosine distance is the persisted retrieval contract and
pgvector supports building the index before rows exist. P06 still owns model/provider
selection, embedding production, and empirical tuning of HNSW parameters.

### Transactions

Repositories add and flush records but never commit. A session/unit-of-work boundary
owned by the caller commits or rolls back the complete operation. This keeps
multi-record writes atomic and makes rollback behavior testable.

### Deletion

P02 does not add blanket soft deletion. Referential actions are explicit. Aggregate
content may cascade within its tenant-owned parent, while append-only audit/review
records use restrictive relationships where preserving history is required. Later
deletion-policy work must reconcile audit retention explicitly rather than inheriting
an accidental convention.

## Consequences

- Tenant identifiers are repeated, but database constraints can reject mismatched
  organization/project/document ancestry without relying on application code.
- Direct mutation attempts fail even when they bypass repositories.
- Status changes need narrow transition operations and may require future migrations
  when lifecycle rules change.
- The 768-dimensional column is a compatibility contract, not a model selection.
- Callers must establish an explicit transaction boundary; forgetting to commit does
  not create partial durable state.

## Alternatives considered

- **Resolve tenants only through joins:** rejected because accidental unscoped queries
  are harder to detect and filter indexes are less direct.
- **Application-only immutability:** rejected because maintenance scripts and direct
  ORM usage could bypass it.
- **Repository methods commit automatically:** rejected because multi-repository
  operations could not roll back atomically.
- **Defer every ANN index to P06:** rejected because P02 explicitly requires a valid
  vector access path; default HNSW construction is valid on an empty nullable column.
