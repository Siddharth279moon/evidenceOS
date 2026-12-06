from __future__ import annotations

from dataclasses import dataclass

from email_validator import EmailNotValidError, validate_email
from pwdlib import PasswordHash


class CredentialInputError(ValueError):
    """Safe validation failure with no credential material in its message."""


def normalize_email(value: str) -> str:
    try:
        normalized = validate_email(value.strip(), check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise CredentialInputError("invalid email address") from exc
    return normalized.casefold()


@dataclass(frozen=True)
class PasswordVerification:
    valid: bool
    replacement_hash: str | None = None


class PasswordService:
    def __init__(
        self,
        minimum_length: int,
        maximum_length: int,
        password_hash: PasswordHash | None = None,
    ) -> None:
        self._minimum = minimum_length
        self._maximum = maximum_length
        self._hasher = password_hash or PasswordHash.recommended()
        self._dummy_hash = self._hasher.hash("evidenceos-dummy-password-never-authenticates")

    def validate(self, password: str) -> None:
        length = len(password)
        if length < self._minimum:
            raise CredentialInputError(f"password must contain at least {self._minimum} characters")
        if length > self._maximum:
            raise CredentialInputError(f"password must contain at most {self._maximum} characters")

    def hash(self, password: str) -> str:
        self.validate(password)
        return self._hasher.hash(password)

    def verify(self, password: str, password_hash: str) -> PasswordVerification:
        if len(password) > self._maximum:
            return PasswordVerification(valid=False)
        valid, replacement = self._hasher.verify_and_update(password, password_hash)
        return PasswordVerification(valid=valid, replacement_hash=replacement if valid else None)

    def verify_unknown(self, password: str) -> None:
        candidate = password if len(password) <= self._maximum else "overlong-rejected-password"
        self._hasher.verify(candidate, self._dummy_hash)
