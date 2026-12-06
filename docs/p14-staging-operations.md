# P14 AWS staging design — inactive

Status: **DESIGNED AND LOCALLY VALIDATED; NOT DEPLOYED**. [ADR-0009](decisions/ADR-0009-zero-cost-portfolio-release.md) supersedes AWS deployment for the zero-cost portfolio release. This runbook is retained as historical design evidence. Do not execute its provisioning or deployment steps under the current no-budget decision. No HTTPS staging, OIDC exchange, rollback rehearsal, live OpenAI call, or AWS bill was verified. Use only disposable, synthetic clean-room data. The P10 held-out lexical Recall@3 baseline is **0/7**; a deployment or safety gate does not establish useful answer quality.

## Architecture and tool choice

CloudFormation is the single infrastructure tool. It is an AWS-native, reviewable template, requires no Terraform state backend, and can be validated locally with `cfn-lint`. `infra/aws/staging.py` generates `staging.generated.json` deterministically to share task configuration without YAML anchors. The generator makes no AWS calls. The generated file is below the 51,200-byte inline template limit. A CloudFormation stack owns the network, data services, IAM, ECR, ALB, DNS, logs, and initial ECS services. Runtime releases register immutable digest-based task definitions and update the ECS services. A later CloudFormation stack update may reset a service to its original task definition; reconcile the stack parameters and live revisions before updating infrastructure.

The planned region is **eu-central-1 (Frankfurt)**. AWS documents RDS PostgreSQL 16.13 with pgvector 0.8.1, `db.t4g.small` compatibility with PostgreSQL 16, and Frankfurt availability for RDS and ElastiCache. Actual account-level engine, instance-class, subnet AZ and capacity availability still require pre-deploy CLI checks. Sources: [RDS extension versions](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html), [RDS instance class support](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.DBInstanceClass.Support.html), [RDS regions](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.RegionsAndAvailabilityZones.html), [ElastiCache regions](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/RegionsAndAZs.html), [AWS services by region](https://aws.amazon.com/about-aws/global-infrastructure/regional-product-services/).

```text
Internet -> Route 53 hostname -> ALB :443 (ACM TLS)
                                |-- API paths -> private Fargate API :8000
                                `-- / and static -> private Fargate Nginx :8080
Private Fargate worker + dispatcher + reranker (Cloud Map DNS)
        |-- private RDS PostgreSQL 16.13 + pgvector
        |-- private ElastiCache Redis 7.1 over TLS
        |-- private S3 bucket through task-role IAM and HTTPS
        `-- outbound provider API through one NAT gateway
```

Five runtime services share a non-root Python image for API, worker, dispatcher and reranker, or use a non-root Nginx frontend image. Each has a distinct ECS command. The Python image includes frozen application dependencies and pinned local embedding/reranker assets. The frontend uses `npm ci` from `package-lock.json`, runs the TypeScript build, and serves only static assets and the generated synthetic P10 report. No API credential is compiled into the frontend. ALB path rules keep browser API calls on the same HTTPS origin. `/metrics` is not exposed through the ALB.

The ALB is public; tasks, RDS and Redis have no public IP. Security groups allow ALB-to-API/web, task-to-reranker, and task-to-DB/Redis on their required ports. S3 blocks public access, requires TLS, encrypts objects, and expires disposable objects after 14 days. RDS is encrypted and has a one-day automated backup retention; Redis has TLS and at-rest encryption, with no durable snapshot. CloudWatch logs retain seven days. The stack deliberately has one NAT, one DB instance, one Redis node and one task per service. It is not highly available.

CloudFormation generates app DB, Redis and JWT secrets. RDS generates and manages its master secret. Only the migration execution role can retrieve the master password; the runtime execution role sees app/Redis/JWT and optional provider secrets. The app task role has access only to its S3 bucket. The web and migration task roles have no S3 permission. The staging OpenAI key must be placed in a separately approved Secrets Manager secret and its **ARN** passed as `OpenAISecretArn`; no key is put in a template, image, log, or chat. Rotation requires a new ECS task deployment because injected secret values do not update in existing tasks. The generated database app role has DML grants, not schema creation; migration uses the managed admin secret.

## Historical spend plan — not authorized for this release

The earlier plan would have required owner approval for **one disposable Frankfurt staging stack for at most 72 hours**. Its inputs were AWS account and operator access, an exact repository owner/name and pre-existing GitHub OIDC provider ARN, a Route 53 hosted zone and hostname, a validated same-region ACM certificate ARN covering that hostname, a globally unique S3 bucket name, a billing-alert email, and an approved Secrets Manager ARN for the clean-room OpenAI key. These are absent, and the owner has withdrawn AWS spend from the release. No AWS resources have been created by this work.

This is an **illustrative low-volume estimate, not a price quote**. Rates below are conservative placeholders to replace with the AWS Pricing Calculator for the owner's account and date before approval; the stack has not been priced by the AWS account. It assumes all five tasks run continuously (6.75 vCPU and 13.5 GiB total), one NAT, single-AZ RDS/Redis, low traffic, 730 hours per month, and no free-tier credits.

| Item | Assumed hourly or period cost | 72-hour test | 730-hour month |
| --- | ---: | ---: | ---: |
| Fargate tasks | $0.419/hour | $30.17 | $305.87 |
| RDS db.t4g.small + 20 GiB | $0.066/hour | $4.75 | $48.18 |
| Redis cache.t4g.micro | $0.030/hour | $2.16 | $21.90 |
| NAT + public IPv4 | $0.055/hour | $3.96 | $40.15 |
| ALB + low LCU use | $0.040/hour | $2.88 | $29.20 |
| S3, ECR, Secrets, CloudWatch, transfer allowance | flat allowance | $5.00 | $15.00 |
| **Estimate** | | **$48.92** | **$460.30** |

The monthly **$75 AWS Budget** sends 50%, 80% and 100% actual-spend email alerts; it is **not a hard spending cap**. Provisioning and teardown can add partial-hour charges, NAT data processing, cross-AZ traffic, public IPv4, snapshots and provider tokens. Set an operator calendar deadline 72 hours after creation and tear down sooner after the live gates. This work created no AWS resources and made no provider calls; actual billed spend is unavailable without account billing access. Review current [Fargate](https://aws.amazon.com/fargate/pricing/), [RDS](https://aws.amazon.com/rds/postgresql/pricing/), [ElastiCache](https://aws.amazon.com/elasticache/pricing/), [ALB](https://aws.amazon.com/elasticloadbalancing/pricing/), and [NAT](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-pricing.html) prices before approval.

## Local verification before account use

From the repository root:

```powershell
.venv\Scripts\python.exe infra/aws/staging.py --output infra/aws/staging.generated.json
.venv\Scripts\python.exe scripts/p14_validate_workflows.py
$env:UV_CACHE_DIR='C:\Projects\evidenceOS\.uv-cache'
uv run --no-project --with cfn-lint==1.60.1 cfn-lint --regions eu-central-1 --template infra/aws/staging.generated.json
.venv\Scripts\ruff.exe format --check .
.venv\Scripts\ruff.exe check .
.venv\Scripts\mypy.exe
.venv\Scripts\pytest.exe -q --basetemp=.pytest-p14 tests/unit tests/integration
docker compose config --quiet
```

The integration migration test creates a uniquely named disposable database and role, applies the real one-off migration under an advisory lock, verifies app-role access and head revision, then removes only those test objects. For an actual account, also run `aws cloudformation validate-template` and create/review a change set before executing it. Validate `postgres 16.13`, `db.t4g.small`, `redis 7.1`, `cache.t4g.micro`, and the selected AZs with regional `describe-db-engine-versions`, `describe-orderable-db-instance-options`, and `describe-cache-engine-versions`. CloudFormation lint cannot prove account capacity or IAM permissions.

## Bootstrap and gated deployment

1. After spend approval, create the CloudFormation stack with `DeployServices=false` and the required parameters. Its ECR repositories, network, RDS, Redis, S3, ALB, secrets, budget and restricted OIDC role become billable. Confirm the ACM certificate and DNS match the intended hostname. Confirm the stack is stable.
2. Build and scan both local images, push them to the created ECR repositories, obtain `@sha256:` image references, then update the stack parameters `AppImageUri` and `WebImageUri` while keeping `DeployServices=false`. This creates the migration, provider-smoke and evaluation task definitions but no app service. The first push needs a temporary approved operator session; do not create a permanent access key.
3. Run `python scripts/p14_deploy.py --bootstrap-migrate --stack <stack> --app-image <immutable-app-uri>` with an approved operator session. The one-off task creates the limited app DB role, applies Alembic head while holding an advisory lock, and grants app DML permissions. Check its exit code and restricted logs. Do not start services on a failed migration.
4. Update the same stack with `DeployServices=true`. Wait for all five ECS services and target groups to be healthy. Verify `https://<host>/health/live`, `/health/ready`, `/`, and the bundled report. Provision only synthetic test identities through an approved operator process; public registration is disabled.
5. Configure GitHub environment `staging` to accept **main only** and require an owner reviewer. Set non-secret environment variables `STAGING_DEPLOY_ROLE_ARN`, `STAGING_STACK_NAME`, and `STAGING_URL`. The CloudFormation OIDC trust policy requires exact `repo:<owner>/<repo>:environment:staging` and `aud=sts.amazonaws.com`; GitHub environment branch protection supplies the branch restriction. Never set `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` in the workflow. See [AWS OIDC guidance](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_create_for-idp_oidc.html).
6. The former staging workflow is retained at `infra/aws/staging.workflow.design.yml`, outside GitHub's active workflow directory. If this design were reauthorized under a future decision, the workflow would assume the scoped role, rebuild and scan candidate images, publish immutable ECR digests, and invoke `p14_deploy.py`. That script captures prior task definitions, runs migrations, updates services, verifies HTTPS readiness, runs P10 component and endpoint evaluation, and invokes the real provider smoke task. Any mandatory failure attempts service rollback. None of these AWS steps ran.

The active zero-cost CI runs backend format, lint, strict typing, unit/integration tests, the frozen P10 CI regression, secret scan, frontend type/lint/unit/build, CloudFormation lint, and workflow validation on standard runners. The browser journey, both container builds, and critical image scans are local release checks because repeated model downloads are too heavy for the routine portfolio CI. An actual public GitHub run is still required before claiming CI is operational. Scan reports and scanner/database version output remain local evidence. `npm audit` findings in build-only dependencies are separate from the deployed static Nginx image and must still be remediated or documented.

The historical staging P10 component run uses the frozen synthetic corpus against staging PostgreSQL. A second one-off task runs `p14_endpoint_evaluate.py`: it creates two isolated synthetic identities internally while public registration remains disabled, uploads all 12 frozen passages as DOCX files through HTTPS, waits for ingestion and indexing, verifies cross-tenant concealment, and scores all 16 queries through authenticated lexical, dense, and fused-reranked retrieval endpoints. It requests deletion of its synthetic projects and saves development/held-out JSON reports to private S3 under `p14-evaluation/`, subject to the bucket's 14-day expiration. The synthetic identities and empty organizations remain until stack teardown; they contain no real personal data. Different source formats and independent document versions mean the endpoint run is a separate measured configuration, not an exact reproduction of the component runner's PDF/page/version provenance. Requirement extraction and conflict metrics in the shared P10 scorer still use the frozen deterministic corpus, not endpoint extraction. Development Recall@3 has the existing 0.30 regression threshold; held-out results have **no quality threshold** and must be reported honestly. Critical safety violations still fail. Neither run measures end-to-end answer quality. The provider task would use a real injected key, an answerable synthetic 42 kPa source and an unanswerable question, but no paid provider call is authorized in this release.

## Migration failure, rollback, and rehearsal

Migrations must be additive and backward compatible with the previous service task definitions. Review each new revision before deploy. Do not use an automatic Alembic downgrade on a failed deployment. For a destructive schema change, stop and take an RDS snapshot under an approved maintenance plan first; the standard 1-day automated backup is not a substitute for a rehearsed point-in-time restore. The one-off migration exits nonzero and leaves existing services untouched on failure. If a later gate fails, `p14_deploy.py` restores the saved task definitions and waits for stability. The schema remains at the newer revision, so backward compatibility is mandatory. A migration that cannot preserve compatibility requires a separate approved plan.

The deploy writes `evaluation/p14/deploy/previous.json` with task ARNs only. An operator with the restricted staging role can run `python scripts/p14_deploy.py --rollback --stack <stack> --manifest <path>`; then check HTTPS readiness and a synthetic authenticated query. Rehearse this on disposable staging data by deploying a healthy previous image, introducing a deliberately failing candidate, observing automatic/manual rollback, and verifying the previous task set and original synthetic data remain usable. No staging rehearsal has run yet.

## Routine operations and incident checks

- **Secret rotation:** update the Secrets Manager value, force new ECS deployments, verify readiness and auth; for the JWT secret, existing tokens become invalid. Rotate the RDS managed master secret through RDS, then rerun a controlled migration task. Rotate the app DB password in the database and Secrets Manager as one coordinated change; otherwise connectivity breaks. Rotate the provider key and inspect logs without printing it.
- **Backup/restore:** RDS automated backups are one day; confirm recovery point and restore into a *separate* disposable instance before trusting the plan. S3 originals expire after 14 days and have no versioning or cross-region copy. Redis has no durable snapshot and may lose queued work. Full stack deletion destroys staging data. Synthetic-only data is mandatory.
- **Scaling:** reranker and API each start one 2-vCPU/4-GiB task; worker one 2-vCPU/4-GiB task; dispatcher 0.5-vCPU/1-GiB; web 0.25-vCPU/0.5-GiB. Raising desired count or task size changes cost and can expose queue contention. The single NAT, DB and Redis are bottlenecks. Check CPU/memory, task restarts, ALB 5xx/latency, DB connections, Redis memory, worker backlog and provider rate limits before scaling.
- **Incident:** check ALB target health and certificate, `/health/live` versus `/health/ready`, ECS stopped reasons and deployment events, restricted CloudWatch logs, RDS status/pgvector, Redis, S3 `HeadBucket`, DNS, NAT, and provider status. Do not copy prompts, evidence text, passwords, bearer tokens or full DSNs into tickets. Restrict CloudWatch access and follow `docs/p11-security.md` for deletion and incident handling.
- **Cost:** check AWS Budget and Cost Explorer after bootstrap and daily until teardown; stop the stack if the 72-hour deadline or approved spend is reached. A budget email does not stop resources automatically.

## Complete teardown

Confirm the staging account/region/stack name and export only synthetic reports needed for evidence. Remove active services with `DeployServices=false` or delete the stack directly. Empty **only the uniquely named staging S3 bucket** after confirming its exact ARN; CloudFormation cannot delete a nonempty bucket. Then delete the CloudFormation stack, wait for deletion, verify ECS tasks, RDS, Redis, NAT/EIP, ALB, ECR, CloudWatch log group, generated secrets, Route 53 record and Budget are gone. Delete the separately owned OpenAI secret and ACM certificate only if they were created solely for this staging run and the owner approves. Check for RDS final snapshots/retained backups and ECR images that may continue billing. Record actual spend from Cost Explorer after charges settle. Do not remove any shared OIDC provider, hosted zone, domain or account resources.

## Current proof and missing gates

On 2026-12-06, both images built locally and Trivy 0.76.2 scanned them with a vulnerability database updated 2026-12-05 19:07:50 UTC (downloaded 2026-12-06 01:47:33 UTC). The reports are in `evaluation/p14/scan/`. The web image had zero findings. The final Ubuntu 24.04 LTS app image had **zero critical, 13 high, 116 medium and 17 low** findings and zero secret findings. The earlier Debian Trixie candidate had one critical `CVE-2026-6653` in `libxml2` pulled in by Tesseract OCR through `libarchive`. The [Debian security tracker](https://security-tracker.debian.org/tracker/CVE-2026-6653) still lists Trixie as vulnerable, while [Ubuntu 24.04 LTS](https://ubuntu.com/security/CVE-2026-6653) has a patched package. The pinned Ubuntu candidate passed non-root runtime imports and a synthetic Tesseract OCR probe before adoption. Earlier critical Python dependency and Alpine OpenSSL findings were also removed. The **critical image and image-secret gate passes locally**, but the remaining high/medium/low findings need continued triage. The locked frontend npm audit reported zero vulnerabilities. A new scan is required on each rebuilt release image because advisory data and packages change.

The final Dockerfile rebuilt with the endpoint evaluator, and that image passed the critical/secret scan gate. An ephemeral app container served `/health/live` with HTTP 200. The frozen lock, Ruff format/lint, strict mypy, workflow validator, CloudFormation synthesis/lint, 186 unit and 101 integration tests (two credential-dependent provider skips), Alembic current head/drift, Compose validation, secret scan, frontend type/lint/build and 9 tests, and the local browser journey passed. Eight focused P14 unit tests passed. The P10 CI and full local component gates passed. The later P15 local endpoint comparison measured held-out Recall@3 of 0/7 lexical, 6.5/7 dense, and 7/7 explicit fused-reranked with zero tenant hits; see [the method and limitations](p15-retrieval-comparison.md). The synthetic projects were deleted. These are local results; no GitHub workflow or AWS staging gate ran.

CI execution remains pending until the owner publishes the repository. OIDC permission testing, account-specific CloudFormation validation, HTTPS staging, actual spend, deployed evaluation, provider tokens/latency/cost, CloudWatch redaction inspection, and rollback rehearsal were never performed. They are outside the zero-cost portfolio release under ADR-0009 and must never be reported as passed.
