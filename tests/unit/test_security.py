from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
import pytest
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pydantic import ValidationError

from evidenceos.config import DEFAULT_AUTH_SIGNING_SECRET, Settings
from evidenceos.domain.enums import OrganizationRole, ProjectRole
from evidenceos.security.passwords import CredentialInputError, PasswordService, normalize_email
from evidenceos.security.policy import Permission, is_allowed
from evidenceos.security.tokens import TokenService, TokenValidationError


class FrozenClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def now(self) -> datetime:
        return self.value


def token_service(clock: FrozenClock, *, secret: str = "a" * 40) -> TokenService:
    return TokenService(
        secret=secret,
        algorithm="HS256",
        issuer="issuer",
        audience="audience",
        lifetime_seconds=300,
        clock_skew_seconds=5,
        clock=clock,
    )


def test_argon2id_password_hashing_and_input_boundaries() -> None:
    passwords = PasswordService(12, 64)
    password = " Unicode passphrase \N{LOCK} "
    encoded = passwords.hash(password)

    assert encoded.startswith("$argon2id$")
    assert password not in encoded
    assert passwords.verify(password, encoded).valid
    assert not passwords.verify(password.strip(), encoded).valid
    assert not passwords.verify("wrong password", encoded).valid
    assert not passwords.verify("x" * 65, encoded).valid
    with pytest.raises(CredentialInputError, match="at least"):
        passwords.hash("short")
    with pytest.raises(CredentialInputError, match="at most"):
        passwords.hash("x" * 65)


def test_outdated_argon2_hash_is_rehashed_after_successful_verification() -> None:
    old = PasswordHash([Argon2Hasher(time_cost=1, memory_cost=8192, parallelism=1)])
    current = PasswordHash([Argon2Hasher(time_cost=2, memory_cost=16384, parallelism=1)])
    service = PasswordService(12, 64, current)
    verification = service.verify("rehash this password", old.hash("rehash this password"))
    assert verification.valid
    assert verification.replacement_hash is not None
    assert current.verify("rehash this password", verification.replacement_hash)


def test_email_normalization_is_case_insensitive_and_unicode_aware() -> None:
    assert normalize_email("  USER@Example.COM ") == "user@example.com"
    assert normalize_email("Stra\u00dfe@example.com") == "strasse@example.com"
    with pytest.raises(CredentialInputError, match="invalid email"):
        normalize_email("not-an-email")


def test_token_round_trip_has_only_minimal_claims() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    service = token_service(clock)
    user_id, session_id = uuid4(), uuid4()
    token, expected = service.issue(user_id=user_id, session_id=session_id)
    payload = jwt.decode(token, options={"verify_signature": False})

    assert set(payload) == {"sub", "sid", "jti", "iss", "aud", "iat", "nbf", "exp"}
    assert service.decode(token) == expected


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"iss": "wrong"}, "invalid_token"),
        ({"aud": "wrong"}, "invalid_token"),
        ({"sub": "not-a-uuid"}, "invalid_claim"),
        ({"iat": "now"}, "invalid_claim"),
        ({"jti": None}, "invalid_token"),
    ],
)
def test_token_claim_validation(change: dict[str, Any], reason: str) -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    service = token_service(clock)
    token, _ = service.issue(user_id=uuid4(), session_id=uuid4())
    payload = jwt.decode(token, options={"verify_signature": False})
    payload.update(change)
    tampered = jwt.encode(payload, "a" * 40, algorithm="HS256")

    with pytest.raises(TokenValidationError) as caught:
        service.decode(tampered)
    assert caught.value.reason_code == reason


def test_token_rejects_signature_algorithm_missing_claim_and_malformed_input() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    service = token_service(clock)
    token, _ = service.issue(user_id=uuid4(), session_id=uuid4())
    payload = jwt.decode(token, options={"verify_signature": False})
    del payload["sid"]
    cases = [
        (jwt.encode(payload, "a" * 40, algorithm="HS256"), "invalid_token"),
        (
            jwt.encode({**payload, "sid": str(uuid4())}, "b" * 40, algorithm="HS256"),
            "invalid_token",
        ),
        (
            jwt.encode({**payload, "sid": str(uuid4())}, "a" * 40, algorithm="HS384"),
            "unsupported_algorithm",
        ),
        ("malformed", "invalid_token"),
    ]
    for candidate, reason in cases:
        with pytest.raises(TokenValidationError) as caught:
            service.decode(candidate)
        assert caught.value.reason_code == reason


def test_token_time_checks_use_injected_clock_and_bounded_skew() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    service = token_service(clock)
    token, claims = service.issue(user_id=uuid4(), session_id=uuid4())
    clock.value += timedelta(seconds=304)
    assert service.decode(token).expires_at == claims.expires_at
    clock.value += timedelta(seconds=1)
    with pytest.raises(TokenValidationError, match="token_expired"):
        service.decode(token)

    future_clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    future_service = token_service(future_clock)
    future_token, _ = future_service.issue(user_id=uuid4(), session_id=uuid4())
    future_clock.value -= timedelta(seconds=6)
    with pytest.raises(TokenValidationError, match="token_not_yet_valid"):
        future_service.decode(future_token)


def test_fixed_role_matrix_is_deny_by_default() -> None:
    owner = {
        permission
        for permission in Permission
        if is_allowed(permission, organization_role=OrganizationRole.OWNER)
    }
    member = {
        permission
        for permission in Permission
        if is_allowed(permission, organization_role=OrganizationRole.MEMBER)
    }
    editor = {
        permission
        for permission in Permission
        if is_allowed(permission, project_role=ProjectRole.EDITOR)
    }
    reviewer = {
        permission
        for permission in Permission
        if is_allowed(permission, project_role=ProjectRole.REVIEWER)
    }
    viewer = {
        permission
        for permission in Permission
        if is_allowed(permission, project_role=ProjectRole.VIEWER)
    }

    assert owner == {
        Permission.READ_ORGANIZATION,
        Permission.UPDATE_ORGANIZATION,
        Permission.MANAGE_ORGANIZATION_MEMBERSHIP,
        Permission.CREATE_PROJECT,
        Permission.READ_PROJECT,
        Permission.MANAGE_PROJECT_MEMBERSHIP,
    }
    assert member == {Permission.READ_ORGANIZATION}
    assert editor == {
        Permission.READ_PROJECT,
        Permission.UPDATE_PROJECT,
        Permission.READ_PROJECT_CONTENT,
        Permission.EDIT_PROJECT_CONTENT,
    }
    assert reviewer == {
        Permission.READ_PROJECT,
        Permission.READ_PROJECT_CONTENT,
        Permission.REVIEW_REQUIREMENT,
    }
    assert viewer == {Permission.READ_PROJECT, Permission.READ_PROJECT_CONTENT}
    assert not is_allowed(Permission.READ_PROJECT_CONTENT)


def test_token_rejects_nonminimal_claims() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    service = token_service(clock)
    token, _ = service.issue(user_id=uuid4(), session_id=uuid4())
    payload = jwt.decode(token, options={"verify_signature": False})
    payload["role"] = "owner"
    expanded = jwt.encode(payload, "a" * 40, algorithm="HS256")
    with pytest.raises(TokenValidationError, match="invalid_claim"):
        service.decode(expanded)


def test_nondevelopment_signing_secret_is_validated_without_disclosure() -> None:
    with pytest.raises(ValidationError) as caught:
        Settings(
            _env_file=None,
            environment="production",
            auth_signing_secret=DEFAULT_AUTH_SIGNING_SECRET,
        )
    assert DEFAULT_AUTH_SIGNING_SECRET not in str(caught.value)
    settings = Settings(_env_file=None, environment="production", auth_signing_secret="x" * 40)
    assert settings.environment == "production"
    assert "x" * 40 not in repr(settings)
