from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from evidenceos.domain.enums import OrganizationRole, ProjectRole


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    user_id: UUID
    session_id: UUID
    email: str
    display_name: str
    created_at: datetime


@dataclass(frozen=True)
class OrganizationContext:
    principal: AuthenticatedPrincipal
    organization_id: UUID
    role: OrganizationRole


@dataclass(frozen=True)
class ProjectContext:
    principal: AuthenticatedPrincipal
    organization_id: UUID
    project_id: UUID
    organization_role: OrganizationRole | None
    project_role: ProjectRole | None
