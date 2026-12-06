from __future__ import annotations


class PersistenceError(Exception):
    """Base error for operation-specific persistence failures."""


class InvalidTransitionError(PersistenceError):
    """Raised when a lifecycle transition is not permitted."""


class TenantMismatchError(PersistenceError):
    """Raised when identifiers do not belong to the supplied tenant scope."""
