# ADR-0009: Zero-cost local portfolio release

- Status: Accepted
- Date: 2026-12-06

## Context

P14 produced a Frankfurt CloudFormation template, non-root container images, an OIDC deployment workflow, migration and rollback code, and a staging runbook. These artifacts were synthesized, built, scanned, and locally tested. No AWS environment, HTTPS endpoint, OIDC exchange, staging rollback, or paid OpenAI call was executed. The owner now has no budget for AWS or paid provider use. Treating unavailable live gates as passed would misrepresent the system.

GitHub documents standard hosted runners in **public** repositories as free; larger runners and some storage uses may be billed. The active CI uses standard `ubuntu-latest` runners and does not deploy or publish images. Source: [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions). An actual public workflow run remains unverified until the owner publishes the repository.

## Decision

The release target is a reproducible local Docker portfolio demo with synthetic data. The original P14 AWS architecture and workflow remain in `infra/aws/` as **inactive design evidence**. The staging workflow is outside `.github/workflows/`, so no successful CI run can trigger AWS deployment. No cloud resource, paid API request, or production promotion belongs to this release.

The active GitHub workflow runs backend formatting, linting, strict typing, unit and integration tests, the frozen small P10 regression gate, secret scanning, frontend install/audit/type/lint/unit/build checks, and local infrastructure design validation. Large model image builds, image scans, and the full browser journey remain documented local release checks; their results must not be described as a public CI run.

The live P14 gates for AWS HTTPS, OIDC, Secrets Manager injection, deployment rollback, provider usage, and account billing are **superseded as portfolio release criteria** and remain explicitly **unverified**. Local replacement gates are Compose health and migration checks, non-root image build and scan, browser upload/query/citation/review/evaluation journey, local rollback/failure documentation, synthetic cleanup, frozen evaluation including an explicit hybrid comparison, and publication hygiene. This changes the release claim, not the historical evidence.

P15 uses a real local Docker stack. A separate Docker API injects the deterministic test provider solely for the synthetic demo; the UI labels it and no footage may call it OpenAI. The normal API without a configured key visibly returns provider failure. A recording script and capture checklist are prepared for optional later use; no video link is published. The README and its real screenshots are the public showcase. A separate GitHub Pages site adds little and could imply that the authenticated app works without its backend, so it is omitted.

## Consequences

The project can show implemented ingestion, retrieval, citation validation, requirements, role checks, local observability, and measured synthetic retrieval results without claiming cloud deployment or production validation. The frozen P10 lexical held-out result remains 0/7. Dense and explicit fused-reranked results are reported separately with their false-positive retrieval on unanswerable cases. The code's answer default is dense; fused reranking is an explicit mode, not the production default.

Public CI operation, fresh-clone behavior on another machine, and any provider-backed answer quality remain pending until actually observed. The owner deferred the video on 2026-12-06; the local guide, recording script, and real screenshots are the demo evidence for this release. A video can be linked later after review, but is not a P15 completion gate. The original AWS design can be reconsidered only through a new explicit decision with funding; it is not part of this zero-cost release.
