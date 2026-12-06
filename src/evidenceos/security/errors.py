from __future__ import annotations


class SecurityServiceError(Exception):
    reason_code = "security_error"


class AuthenticationFailed(SecurityServiceError):
    reason_code = "invalid_credentials"


class RegistrationDisabled(SecurityServiceError):
    reason_code = "registration_disabled"


class RegistrationConflict(SecurityServiceError):
    reason_code = "registration_conflict"


class ResourceNotFound(SecurityServiceError):
    reason_code = "resource_not_found"


class PermissionDenied(SecurityServiceError):
    reason_code = "permission_denied"


class LastOwnerViolation(SecurityServiceError):
    reason_code = "last_active_owner"
