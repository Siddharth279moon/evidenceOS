# P03 authentication and authorization

P03 is a bounded development/demo authentication system, not production-grade or
enterprise identity infrastructure.

## Authentication flow

Registration validates and canonicalizes an email, checks the configured password
length, hashes it with Argon2id, and atomically writes the user, credential, and audit
event. Login uses the same generic failure response for an unknown email, wrong
password, or inactive account. Unknown accounts still run Argon2 verification against
a dummy hash. Successful login creates one server-side session and returns a
short-lived bearer token. Logout idempotently revokes that session; a still-validly
signed token then fails because every request checks PostgreSQL.

Tokens contain no tenant or role claims. Current organization/project memberships are
resolved from PostgreSQL for every protected operation. Tenant IDs supplied in paths
are selectors only and never authorization evidence.

## Permission matrix

| Permission | Owner | Org member | Editor | Reviewer | Viewer |
|---|---:|---:|---:|---:|---:|
| Read organization | allow | allow | deny | deny | deny |
| Update organization | allow | deny | deny | deny | deny |
| Manage organization membership | allow | deny | deny | deny | deny |
| Create project | allow | deny | deny | deny | deny |
| Read project metadata | allow | deny | allow | allow | allow |
| Update project metadata | deny | deny | allow | deny | deny |
| Manage project membership | allow | deny | deny | deny | deny |
| Future project-content read | deny | deny | allow | allow | allow |
| Future project-content edit | deny | deny | allow | deny | deny |
| Future requirement review | deny | deny | deny | allow | deny |

Permissions absent from the programmatic matrix are denied. An owner without explicit
project membership may administer project metadata/membership but cannot access future
project content.

## API semantics

- Missing or invalid authentication: `401` plus `WWW-Authenticate: Bearer`.
- Existing accessible resource but forbidden action: `403`.
- Nonexistent or cross-tenant direct identifier: identical `404` response.
- Lists are membership-scoped and never enumerate unrelated tenants.

Project creation verifies organization-owner authority and atomically creates the
project, creator editor membership, and audit event. The final active organization
owner cannot be removed or demoted.

## Audit policy and limitations

Security audit rows record actor, tenant/resource context, named action, outcome,
stable reason, request ID, and allowlisted metadata. PostgreSQL rejects updates and
deletes. Passwords, hashes, tokens, authorization headers, request bodies, and signing
secrets are forbidden from metadata and logs.

Registration can be disabled. Access tokens are short lived and are not refreshable.
Redis-backed brute-force throttling, MFA, SSO, email verification, password recovery,
invitation email, key rotation automation, browser token management, and RLS are
deferred. Browser clients must not store bearer tokens in `localStorage`; a later UI
must use an appropriate hardened session strategy.
