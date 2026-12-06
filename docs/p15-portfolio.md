# Truthful portfolio language

## Short project description

EvidenceOS is a locally runnable, multi-tenant engineering-document prototype. It ingests versioned PDF/DOCX files, indexes source passages, answers with citations through a deterministic local demo provider, extracts and reconciles requirements, and supports human review. AWS staging was designed and locally validated but not deployed.

## CV bullets (draft)

- Built a Python/FastAPI, PostgreSQL/pgvector, Celery, MinIO, and React prototype for versioned technical-document ingestion, evidence retrieval, citations, conflict review, and tenant isolation.
- Evaluated lexical, dense, and fused plus reranked retrieval on 16 frozen synthetic cases via an authenticated local endpoint: held-out Recall@3 was 0/7, 6.5/7, and 7/7 respectively; documented an unanswerable retrieval failure for dense and fused modes. Dense is the answer API default; fused plus reranked is explicitly selected.
- Added deterministic local browser and integration checks, a small offline evaluation gate, secret-pattern scanning, and locally validated AWS infrastructure design. No production deployment, customer use, or live paid-provider verification is claimed.

## Interview notes

Walk through the upload-to-answer path and show the citation provenance. Explain the role boundary, append-only audit, deletion flow, and version conflict reviewer decision. Separate deterministic test-provider behavior from the production provider adapter. Point out that the 16-case synthetic retrieval comparison cannot estimate real-world accuracy; the original P10 lexical 0/7 result remains visible. Explain why AWS staging and live provider gates remain unverified under a zero-cost release. The local app-image scan retained 13 high findings, so make no production-security claim. Do not say GitHub CI is operational until a public hosted run passes.
