# EvidenceOS clean-room policy

## P05 synthetic fixture manifest

The files under `tests/fixtures/p05` are generated wholly inside this repository by
`scripts/generate_p05_fixtures.py`. Their text and layouts are synthetic and contain no
third-party document content. `native-text-table.pdf` and `scanned.pdf` are generated
with ReportLab/Pillow, `lists-and-table.docx` with python-docx, and the negative PDF
variants from the synthetic PDF using pypdf or literal malformed bytes. They may be
regenerated for parser evaluation; no external dataset or confidential source is used.

## Purpose and applicability

This policy applies to every contribution to EvidenceOS, including source code,
configuration, prompts, schemas, tests, fixtures, evaluation cases, screenshots,
documentation, demos, issue text, and generated artifacts. Its purpose is to make the
project independently reproducible without confidential or employer-derived material.

## Allowed inputs

A contribution may use only material that is one of the following and whose origin is
recorded:

- created from first principles specifically for EvidenceOS;
- synthetic and reviewed for accidental resemblance to private material;
- public-domain material;
- openly licensed material used within its license terms; or
- private material for which the repository owner has explicit, documented authority
  to use for this project (private material must not be committed unless redistribution
  is also authorized).

General knowledge, published standards concepts, and public API documentation may
inform independent design. No private artifact may be kept open as a translation or
copying reference while an EvidenceOS artifact is written.

## Prohibited inputs and transformations

Do not copy, paraphrase closely, translate, transcribe, screenshot, derive fixtures
from, or structurally imitate:

- employer or former-employer repositories, code fragments, internal tools, or
  architecture documents;
- proprietary prompts, hidden instructions, evaluation rubrics, or agent workflows;
- customer, prospect, supplier, or partner documents and data;
- company-specific variable names, taxonomies, schemas, identifiers, business rules,
  or terminology;
- screenshots, traces, tickets, chats, emails, logs, dashboards, or recordings that
  contain private information;
- benchmark questions, accepted answers, evidence spans, or adversarial cases derived
  from confidential material; or
- secrets, credentials, personal data, contractual data, or non-public operational
  metrics.

Remembering the substance of private material does not make it safe to recreate. If a
contributor cannot explain an artifact's independent origin, it must not be included.

## Provenance requirements

Before a document or dataset is selected, add it to `data/dataset-manifest.yaml` with:

- a stable source identifier, title, origin, and source URI;
- exact license or usage terms and the date those terms were checked;
- acquisition/creation date and SHA-256 checksum for every locally available file;
- its EvidenceOS document role;
- whether redistribution is allowed; and
- whether the repository may contain the file or only a retrieval script/reference.

Derived PDF/DOCX files must receive their own manifest entry and checksum; inheriting
a source-text checksum is not sufficient. Public availability alone is not permission
to redistribute.

## Evaluation isolation

- Development and held-out cases are stored and versioned separately.
- Every case references only manifest-listed documents and exact authorized evidence.
- Held-out expected answers and evidence must not be used to tune prompts, retrieval,
  thresholds, or implementation choices.
- Cases inspired by work experience must be rewritten from a blank page using
  synthetic facts; if independent origin is uncertain, discard them.
- Prompt-injection and tenant-attack cases use invented names, identifiers, and text.

## Contribution check

Every contributor must be able to answer yes to all of these before committing:

1. I can identify the origin and permission basis for every added artifact.
2. I did not consult or reproduce confidential material while creating it.
3. Any third-party notices, attribution, and redistribution restrictions are recorded.
4. Local source files match the manifest checksum.
5. Names, paths, domains, screenshots, and examples contain no private identifiers.
6. Evaluation cases are assigned to exactly one split and do not leak held-out labels.

Reviewers should inspect diffs, run the manifest/schema validation, verify available
checksums, and scan for credentials, email addresses, private filesystem paths, and
unapproved organization/domain names.

## Incident handling

If potentially prohibited material is found:

1. stop redistribution and do not quote the suspected content in an issue;
2. identify affected files and commits using minimal metadata;
3. notify the repository owner privately;
4. remove the material and rotate any exposed secret;
5. replace contaminated evaluation cases and invalidate results based on them; and
6. document the remediation without preserving the sensitive content.

When provenance or permission is unresolved, the artifact is excluded and the
relevant phase remains incomplete.
