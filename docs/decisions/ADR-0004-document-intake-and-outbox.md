# ADR-0004: Immutable intake, scoped idempotency, and transactional outbox

- Status: Accepted
- Date: 2026-09-01

## Context

P04 crosses PostgreSQL, private S3-compatible storage, and Redis/Celery without a
distributed transaction. Upload retries, concurrent requests, relay redelivery, and
worker loss must not duplicate logical versions, jobs, or originals. P04 may inspect
file signatures and DOCX ZIP metadata, but parsing belongs to P05.

## Decision

Validate authorization before application upload processing. Stream into a bounded
spooled file while calculating SHA-256, then validate the extension, claimed media
type, signature, and DOCX central-directory safety metadata. Do not extract document
text. P04 enforces byte and ZIP-bomb limits; reliable PDF content page counting and
DOCX pagination are deferred because they require P05 parsing or rendering.

Scope required idempotency keys to actor, organization, project, and operation. A
PostgreSQL advisory transaction lock serializes a scope, while unique constraints are
the final safeguard. The request fingerprint includes safe metadata and checksum.
Equal key/fingerprint returns the reserved result; a changed fingerprint conflicts.
Equal content within one logical document reuses its immutable version. Changed
content locks the document and allocates the next version number.

Write originals once with a conditional S3 operation under server-generated keys.
Store checksum, size, and an upload-attempt marker as object metadata and verify them
with HEAD. If the database transaction fails after a new object write, delete only
when the object's marker proves it belongs to that uncommitted attempt. Committed
objects have no application mutation API. Orphan reconciliation compares generated
keys/markers against committed version rows.

Persist version, ingestion job, audit event, and one dispatch-outbox row atomically.
The relay locks pending rows with `FOR UPDATE SKIP LOCKED`; publication may repeat,
but workers lock jobs and accept only valid current states. Retry resets the same
job/outbox rather than creating a second logical dispatch.

The P04 worker only verifies object size/checksum metadata and moves a locked job and
version to `needs_review` with `PARSER_NOT_IMPLEMENTED`. It never creates pages,
chunks, embeddings, retrieval records, or a `ready` version.

## Consequences

- A PostgreSQL transaction remains open during the conditional object write. This is
  bounded by upload/storage timeouts and favors correctness over throughput in P04.
- Broker outage leaves a visible pending outbox row for later relay recovery.
- Object-store failure cannot produce a successful version response.
- Database administrators and object-store administrators remain trusted.
- Malware scanning, public downloads, presigned URLs, browser UI, OCR, parsing, and
  semantic page limits are deferred.
