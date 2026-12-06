# ADR-0005: Bounded, provenance-preserving extraction and atomic replacement

- Status: Accepted
- Date: 2026-09-02

## Context

P05 must turn immutable PDF and DOCX originals into evidence without making OCR an
unbounded fallback, hiding parser failures, or exposing partially replaced evidence
during reprocessing. PDF pages have coordinates; DOCX generally has a structural
order but no reliable page geometry.

## Decision

All parsers produce a typed, parser-independent intermediate representation before
database writes. Each block and table carries its version, page or DOCX structural
location, section path, method, original text, parser version, quality, warnings, and
optional coordinates/confidence. PDF native text is preferred. OCR runs only when a
page has insufficient native text and an image-based scan signal. Page count, OCR page
count, per-page pixels, total pixels, task duration, source bytes, blocks, tables, and
cells are bounded by validated configuration.

Use `pdfplumber` for native PDF text/tables, `pypdfium2` for bounded rendering,
`python-docx` for DOCX structure, Pillow for images, and Tesseract 5.3 with English
language data in the application image. Tesseract is invoked with an argument vector,
`shell=False`, a timeout, and no user-derived command arguments.

Persist a historical extraction-run summary and validation report for every attempt.
Only one run per immutable version is active. A successful parse replaces pages,
blocks, tables, and cells in one PostgreSQL transaction, superseding the prior run.
Parsing, OCR, cancellation, or final persistence failure leaves the prior active
evidence untouched. A canonical hash covers the complete typed representation.

PDF pages are page-addressable and may carry bounding boxes. DOCX units use stable
body-order structural paths and heading ancestry. DOCX pagination and arbitrary
floating-layout reconstruction are explicitly unavailable. Table cells retain zero-
based row/column and merged-cell spans; PDF table reconstruction remains heuristic.

## Consequences

- OCR dependency failure is retryable; malformed/encrypted/unsupported documents and
  mandatory budget violations are safe terminal failures.
- Low-confidence or incomplete but usable output becomes `needs_review`; clean output
  becomes `ready`; a parse with no usable evidence becomes `failed` with a visible
  stable error code.
- Read APIs expose evidence and validation data only after existing project-content
  authorization. Reprocessing requires editor permission and is audited.
- OCR languages other than English, handwriting-specialized recognition, exact DOCX
  pagination, and advanced table/layout models remain documented limitations.
