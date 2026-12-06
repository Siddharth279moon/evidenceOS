from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt

from evidenceos.security.clock import Clock


class TokenValidationError(ValueError):
    """Internal token failure carrying only a stable reason code."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class TokenClaims:
    subject: UUID
    session_id: UUID
    token_id: UUID
    issued_at: int
    not_before: int
    expires_at: int


class TokenService:
    REQUIRED_CLAIMS = ("sub", "sid", "jti", "iss", "aud", "iat", "nbf", "exp")

    def __init__(
        self,
        *,
        secret: str,
        algorithm: str,
        issuer: str,
        audience: str,
        lifetime_seconds: int,
        clock_skew_seconds: int,
        clock: Clock,
    ) -> None:
        if algorithm != "HS256":
            raise ValueError("unsupported configured token algorithm")
        self._secret = secret
        self._algorithm = algorithm
        self._issuer = issuer
        self._audience = audience
        self._lifetime = lifetime_seconds
        self._skew = clock_skew_seconds
        self._clock = clock

    def issue(self, *, user_id: UUID, session_id: UUID) -> tuple[str, TokenClaims]:
        now = self._clock.now()
        issued_at = int(now.timestamp())
        expires_at = int((now + timedelta(seconds=self._lifetime)).timestamp())
        token_id = uuid4()
        payload: dict[str, Any] = {
            "sub": str(user_id),
            "sid": str(session_id),
            "jti": str(token_id),
            "iss": self._issuer,
            "aud": self._audience,
            "iat": issued_at,
            "nbf": issued_at,
            "exp": expires_at,
        }
        token = jwt.encode(payload, self._secret, algorithm=self._algorithm)
        return token, TokenClaims(
            subject=user_id,
            session_id=session_id,
            token_id=token_id,
            issued_at=issued_at,
            not_before=issued_at,
            expires_at=expires_at,
        )

    def decode(self, token: str) -> TokenClaims:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != self._algorithm:
                raise TokenValidationError("unsupported_algorithm")
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=[self._algorithm],
                issuer=self._issuer,
                audience=self._audience,
                options={
                    "require": list(self.REQUIRED_CLAIMS),
                    "verify_exp": False,
                    "verify_nbf": False,
                    "verify_iat": False,
                },
            )
            if set(payload) != set(self.REQUIRED_CLAIMS):
                raise TokenValidationError("invalid_claim")
        except TokenValidationError:
            raise
        except jwt.InvalidTokenError as exc:
            raise TokenValidationError("invalid_token") from exc

        try:
            subject = UUID(str(payload["sub"]))
            session_id = UUID(str(payload["sid"]))
            token_id = UUID(str(payload["jti"]))
            issued_at = self._integer_claim(payload, "iat")
            not_before = self._integer_claim(payload, "nbf")
            expires_at = self._integer_claim(payload, "exp")
        except (KeyError, TypeError, ValueError) as exc:
            raise TokenValidationError("invalid_claim") from exc

        now = int(self._clock.now().timestamp())
        if issued_at > now + self._skew or not_before > now + self._skew:
            raise TokenValidationError("token_not_yet_valid")
        if now >= expires_at + self._skew:
            raise TokenValidationError("token_expired")
        if expires_at <= issued_at or not_before > expires_at:
            raise TokenValidationError("invalid_claim")
        return TokenClaims(
            subject=subject,
            session_id=session_id,
            token_id=token_id,
            issued_at=issued_at,
            not_before=not_before,
            expires_at=expires_at,
        )

    @staticmethod
    def _integer_claim(payload: dict[str, Any], name: str) -> int:
        value = payload[name]
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} must be an integer")
        return int(value)
