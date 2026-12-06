# ADR-0003: Bounded authentication, revocable sessions, and named permissions

- Status: Accepted
- Date: 2026-09-01
- Decision owners: EvidenceOS repository owner and implementation maintainers

## Context

P03 must protect every tenant API before document transport exists. Mutable roles in
bearer tokens would delay membership revocation, while stateless tokens alone cannot
support immediate logout. Organization ownership and project-content access also have
different semantics and must not collapse into a global administrator role.

## Decision

Use Argon2id through `pwdlib[argon2]` with bounded password input. Store hashes in a
one-to-one credential table, separate from user profiles. Normalize validated email
addresses by trimming and case-folding the complete address; PostgreSQL additionally
enforces a unique `lower(email)` index. No provider-specific dot or plus rewriting is
performed.

Issue short-lived HS256 access tokens containing only `sub`, `sid`, `jti`, `iss`,
`aud`, `iat`, `nbf`, and `exp`. Verification hard-codes HS256 and validates every
claim with a small configured skew and injectable clock. Each request resolves the
active user and server-side session from PostgreSQL. Logout, expiry, deactivation, or
membership removal therefore takes effect immediately. P03 has no refresh token;
expiry requires login again. HS256 is deliberately limited to this single service;
rotation briefly requires accepting old and new secrets or invalidating sessions, a
future operational control.

Authorization uses a deny-by-default `Permission` enum and explicit role-to-action
sets. Organization owners administer organizations, project creation, and membership,
but receive no project-content permission without an explicit project membership.
Composite tenant keys and scoped repositories remain the storage enforcement layer;
PostgreSQL RLS is deferred because the current application database role is not a
proven non-bypassing role.

Security audit events use a separate append-only table and a small allowlist for
metadata. Successful mutations and their audit row share a transaction. Failed login
and authorization events are written in a separate transaction after failed business
work is rolled back.

## Consequences

- Stolen access tokens remain usable only until token/session expiry or explicit
  revocation, but P03 has no device binding or refresh-token rotation.
- Every protected request incurs PostgreSQL session and membership resolution.
- Organization owners must explicitly join projects before future content access.
- Password verification is intentionally expensive; distributed throttling is
  deferred to P11 and this demo/local system must not be exposed as an Internet-scale
  identity provider.

## Alternatives considered

- **Roles in JWTs:** rejected because removals and role changes would remain stale.
- **Stateless JWT logout:** rejected because immediate revocation is required.
- **Asymmetric signing:** deferred; a single verifier/issuer does not yet justify key
  distribution complexity.
- **Global organization-owner content access:** rejected as excessive privilege.
- **PostgreSQL RLS now:** deferred until a non-bypassing role and forced-policy test
  harness exist.
