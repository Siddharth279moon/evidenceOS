# P15 local portfolio release record

Status: **P15 COMPLETE** for the zero-cost local portfolio scope under ADR-0009. The [annotated v0.1.0 release](https://github.com/Siddharth279moon/evidenceOS/releases/tag/v0.1.0) identifies the tested release commit. This later `main` documentation update records completion without moving the tag. No video is part of this release.

## Tagged release and reproducible inputs

| Input | Exact value |
| --- | --- |
| Repository | [Siddharth279moon/evidenceOS](https://github.com/Siddharth279moon/evidenceOS) |
| Tagged release commit | `7019524139da67e2120d05e06aa11515a2271ff5` |
| Backend lockfile, `uv.lock` SHA-256 | `a150a7e07b4db41a85bf43b785abec92b7486d3c5efa165b64949a90ee188358` |
| Frontend lockfile, `frontend/package-lock.json` SHA-256 | `a7a9f99ffd428853386f76fb28dd011f5dfbdafce213828d5b8ef5fdd9d8751b` |
| Alembic head | `a8d1c62f39e4` |
| Frozen dataset | `evaluation/p10/dataset-v1.json`, version `p10-v1`, SHA-256 `0abed49d9954a85d464e28612afcbdf2f8cf1e9651a63d469f4cddbbb6902af9` |
| Dataset manifest, `evaluation/p10/manifest-v1.json` SHA-256 | `97c95bec64114764d0475067219843e367d950cc40192edadea0f61764438843` |
| Embedding model revision | `BAAI/bge-base-en-v1.5` at `a5beb1e3e68b9ab74eb54cfd186867f64f240e1a` |
| Reranker revision | `cross-encoder/ms-marco-MiniLM-L6-v2` at `233902d25c440f23af6f7d6e94d2946bac0bee0a` |
| Answer prompt version | `p08-grounding-v1` |
| Local object store | `pgsty/silo:RELEASE.2026-11-12T00-00-00Z`, image digest `sha256:c20d112390b9a9ce8c11b8af95ad35bcaa62f4759663c09c936cd8d2b511f329` |

## Observed verification

- [GitHub Actions run 47652661140](https://github.com/Siddharth279moon/evidenceOS/actions/runs/47652661140) passed backend quality, frontend, and infrastructure for the tagged release commit `7019524139da67e2120d05e06aa11515a2271ff5`. Its public [annotated tag](https://github.com/Siddharth279moon/evidenceOS/tree/v0.1.0) peels to that exact commit; the GitHub Release is published, neither draft nor prerelease.
- A separate public checkout at the candidate commit started its own Docker Compose project using fresh volumes. Alembic upgraded from the baseline to `a8d1c62f39e4`. Backend results: 186 unit tests passed; 101 integration tests passed and two optional live-provider tests skipped because no credential was configured. The integration suite reported no new Alembic upgrade operations. The frozen P10 CI evaluation gate passed at Recall@3 `2.0/6` over eight CI cases.
- The checkout frontend passed type checking, linting, nine tests, and its production build. From that same checkout, `EVIDENCEOS_DEMO_API_EXTERNAL=true; npm run test:e2e` passed its one Playwright journey in 46.7 seconds against the isolated Docker demo API at `127.0.0.1:8001` and normal API at `127.0.0.1:8000`. The [browser test](../frontend/tests/e2e/journey.spec.ts) asserted valid and malformed uploads, indexed query and cited original PDF page, stale-review conflict and saved edit, viewer mutation denial (HTTP 403), frozen evaluation display, and normal-provider-unavailable state. Its `finally` block received HTTP 202 for project deletion; a database query then found zero projects named `P13 synthetic review`. The isolated Compose stack was stopped without deleting its volumes. The original workspace and volumes were preserved.
- The publication audit selected 284 candidate files after this record was added. Candidate-file secret, private-email, linked-file, and size checks found no issue; the secret-pattern scan passed. Documentation links and frozen claims passed across seven files. The application code has no declared reuse license. The synthetic dataset declares CC0; the separately pulled Silo object-store image is AGPL-3.0-or-later and is not included in this repository.

## Evaluation and limits

The frozen P10 lexical held-out Recall@3 is **0/7**. The separate authenticated local endpoint comparison on the same cases measured lexical **0/7**, dense **6.5/7**, and explicit fused plus reranked **7/7**. Dense is the answer API default; fused plus reranked requires explicit selection. Dense and fused both failed the empty-retrieval unanswerable check. These are small synthetic retrieval measurements, not measured live answer quality. See the [method and six reports](p15-retrieval-comparison.md).

The locally scanned demo image had zero critical and zero secret findings, but **13 high**, 116 medium, and 17 low findings remain. Tenant, role, and deletion checks are local test evidence; production security is unverified. AWS infrastructure and OIDC deployment were designed and locally validated, but no AWS environment, live HTTPS, rollback, or paid provider was used. Provider cost and real-user impact are unmeasured. The available showcase is the [reproducible local demo](p15-local-demo.md) and [real UI screenshots](assets/).

## Completion boundary

The fresh-checkout browser journey, disposable-project cleanup, publication audit, documentation and secret checks, hosted three-job CI, and public annotated tag were observed. This `main` update records that completion after the tag. The tag remains on the tested `7019524` release commit; this status-only documentation commit does not alter the release artifact. Its hosted CI result is reported separately because a commit cannot contain the result of its own future run.
