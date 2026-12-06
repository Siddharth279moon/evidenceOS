# P03 threat model

## Assets and boundaries

Protected assets are password hashes, signing material, sessions, user profiles,
organization/project metadata, membership/role assignments, tenant existence, and
security audit history. Trust boundaries are the untrusted HTTP client, FastAPI input
validation, token verification, authorization contexts, PostgreSQL, and local
configuration. Attackers may send arbitrary requests and identifiers, replay stolen
tokens, forge token structures, register accounts when enabled, and hold legitimate
low-privilege accounts in another tenant. They do not control the host or database
administrator in the P03 model.

## Threats, controls, and residual risk

| Threat | P03 control | Residual/deferred risk |
|---|---|---|
| Password theft | Argon2id, separate hash table, no plaintext/logging | Host/database compromise; MFA deferred |
| Brute force / stuffing | Expensive hash, generic errors, dummy verification | Distributed throttling deferred to P11 |
| Account enumeration | Same login status/body for unknown and wrong password | Registration duplicate response may reveal an address to the registrant |
| Token theft/replay | Short lifetime, server session check, immediate revocation | No device binding or refresh rotation |
| Expired, early, malformed, forged token | Fixed HS256, required claims, issuer/audience/time/UUID checks | Signing-key compromise invalidates assurance |
| Algorithm confusion | Verification hard-codes one configured HS256 algorithm | Future algorithm migration needs an ADR |
| Inactive user / revoked session | Database check on every request | Database availability required |
| Horizontal escalation / IDOR | Trusted contexts, scoped queries, safe 404 | Future endpoints must reuse dependencies |
| Vertical escalation | Explicit named-permission matrix, deny by default | No enterprise policy engine |
| Client tenant-ID manipulation | Server derives membership; IDs are selectors only | RLS deferred |
| List leakage | Membership-filtered queries | Query review remains required for later tables |
| Cross-tenant membership manipulation | Owner checks plus composite foreign keys | Compromised owner can administer its own tenant |
| Credential logging | No body/auth-header logging; redaction tests | Third-party infrastructure must preserve policy |
| Audit tampering | Separate append-only table and DB trigger | Database administrators remain trusted |

Cross-tenant attempts return the same client-facing 404 as random identifiers while
recording only safe internal resource context. Successful mutations and audit events
commit together; failure audit uses an independent transaction so rollback does not
erase the security signal.

## Explicitly deferred controls

Enterprise SSO, social login, MFA, password recovery, email verification delivery,
refresh tokens, automated signing-key rotation, Redis login throttling, RLS, security
certification, and Internet-exposure claims are outside P03.
