# P04 document intake

## Lifecycle and consistency

`request -> authentication and authorization -> bounded spool -> validation and SHA-256
-> scoped idempotency -> conditional immutable storage -> database state and outbox
-> task dispatch -> placeholder integrity verification -> needs review`

Authorization is completed before the endpoint parses the multipart body. The file is
then copied in 64 KiB chunks to a bounded `SpooledTemporaryFile`; the configured byte
limit is enforced during that copy and SHA-256 is calculated at the same time. Temporary
resources are closed on every path.

PostgreSQL, object storage, and Redis do not share a transaction. Document, version,
job, idempotency, audit, and outbox rows are committed together. The object is written
conditionally during that unit of work and verified by HEAD metadata. If the database
work fails, compensation deletes only an object carrying the current uncommitted
upload-attempt marker. Publication occurs from the durable outbox. Pending rows survive
broker outages, relays use `FOR UPDATE SKIP LOCKED`, and duplicate publication is safe.

## Validation and storage policy

Only `.pdf`/`application/pdf` and
`.docx`/`application/vnd.openxmlformats-officedocument.wordprocessingml.document` are
accepted. P04 checks extension, claimed MIME, signature, non-empty content, size, and
safe filename metadata. DOCX validation reads ZIP central-directory metadata only,
requires `[Content_Types].xml` and `word/document.xml`, and rejects traversal,
absolute/backslash paths, normalized duplicates, encryption, malformed archives, and
configured ZIP-bomb thresholds. It never extracts text.

Object keys contain only generated UUIDs:
`tenants/{organization}/projects/{project}/documents/{document}/versions/{version}/original`.
The S3-compatible bucket and objects are private. Writes use `If-None-Match: *`; no
application endpoint can overwrite, delete, download, or disclose the storage key.
PostgreSQL and object metadata retain the byte size and checksum, which are verified
after upload and again by the worker.

## Idempotency and versions

`Idempotency-Key` is mandatory for document/version creation and is scoped to actor,
organization, project, and operation. Its persisted fingerprint includes the operation,
safe metadata, content size, and checksum.

- Same key and fingerprint returns the original result.
- Same key with changed input returns a redacted `409`.
- The same checksum in one logical document reuses that version and job.
- Changed content creates the next immutable version under a document lock.
- Equal content in a different logical document remains a distinct business record.

Unique constraints are the final safeguard for scoped requests, document version
numbers/checksums, one job per version, and one outbox row per job.

## API and authorization

| Endpoint | Editor | Reviewer/viewer | No project membership |
|---|---:|---:|---:|
| `POST /projects/{project_id}/documents` | allow | deny | hidden/deny |
| `POST /documents/{document_id}/versions` | allow | deny | hidden/deny |
| document/version/job `GET` routes | allow | allow | hidden/deny |
| `POST /ingestion-jobs/{job_id}/retry` | allow | deny | hidden/deny |
| `POST /ingestion-jobs/{job_id}/cancel` | allow | deny | hidden/deny |

The exact read routes are `GET /projects/{project_id}/documents`,
`GET /documents/{document_id}`, `GET /documents/{document_id}/versions`,
`GET /document-versions/{version_id}`, and `GET /ingestion-jobs/{job_id}`.
Authentication failures are `401`; known same-tenant resources with insufficient
permission are `403`; missing or cross-tenant identifiers use the established
non-disclosing `404`. Organization ownership alone does not grant project-content
access. Responses expose safe IDs, metadata, checksums, state, error category/code,
and timestamps--never object endpoints, keys, credentials, task errors, or content.

Example creation fields are multipart `title`, `role`, and `file`, with headers
`Authorization: Bearer <token>` and `Idempotency-Key: <stable client key>`.

## Job and failure policy

| Current state | Normal next state | Retry/cancel behavior |
|---|---|---|
| `queued` | `running` | cancel allowed |
| `running` | `needs_review`, `failed`, or `cancelled` | cancellation wins final lock |
| `needs_review` | terminal in P04 | explicit retry returns same job to `queued` |
| `failed` | terminal | explicit retry returns same job to `queued` |
| `cancelled` | terminal | repeat cancellation is harmless |
| `ready` | never produced by P04 | reserved for P05 |

The placeholder task receives only the job UUID, locks state, verifies object metadata,
and intentionally ends at `needs_review / PARSER_NOT_IMPLEMENTED`. Duplicate deliveries
are no-ops. Celery uses JSON, late acknowledgements, prefetch 1, replay-safe worker-loss
behavior, bounded exponential storage retry, and soft/hard time limits. Safe categories
distinguish validation, storage, dispatch, timeout, transient dependency, permanent
processing, parser-not-implemented, and cancellation failures. Exhausted worker or
outbox retries become visible terminal failures and security audit events.

## Configuration defaults

All values use the `EVIDENCEOS_` prefix. Development defaults are: 25 MiB upload,
1 MiB memory spool, 255 filename characters, 2,000 DOCX entries, 100 MiB aggregate
uncompressed DOCX size, 25 MiB per entry, compression ratio 100, three ingestion
attempts, and 60/90-second soft/hard limits. S3 settings cover endpoint, region,
access/secret keys, bucket, TLS mode, 2/10-second connect/read timeouts, and two SDK
retries. `.env.example` lists every override. Secrets must be supplied securely outside
development and are never returned or logged.

## Recovery and limitations

After a Redis outage, restore Redis and run the relay again; pending rows are durable.
After MinIO recovery, replaying the task is safe. A terminal outbox row or failed job is
operator-visible and can be explicitly retried after the dependency is healthy. Orphan
reconciliation must compare generated object keys/upload markers with committed version
rows and delete only a demonstrably uncommitted object.

P04 has no parsing, OCR, PDF page counting, reliable DOCX pagination, malware scanner,
content disarm, browser upload UI, public/presigned download API, cloud infrastructure,
pages, chunks, embeddings, retrieval, or LLM behavior. DOCX pagination depends on a
rendering engine, fonts, and layout and is deliberately deferred. `needs review /
PARSER_NOT_IMPLEMENTED` is intentional until P05 is separately authorized.
