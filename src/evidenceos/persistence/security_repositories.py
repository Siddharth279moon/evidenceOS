from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from evidenceos.domain.enums import (
    AuditOutcome,
    OrganizationRole,
    ProjectRole,
    SecurityAction,
    SessionRevocationReason,
)
from evidenceos.persistence.models import (
    AuthenticationSession,
    Organization,
    OrganizationMembership,
    PasswordCredential,
    Project,
    ProjectMembership,
    SecurityAuditEvent,
    User,
)

AUDIT_METADATA_ALLOWLIST = frozenset(
    {"client_family", "target_role", "source", "document_role", "media_type", "error_code"}
)


class SecurityRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def find_user_by_email(self, normalized_email: str) -> User | None:
        return self.session.scalar(
            select(User).where(func.lower(User.email) == normalized_email.casefold())
        )

    def get_user(self, user_id: UUID) -> User | None:
        return self.session.get(User, user_id)

    def get_credential(self, user_id: UUID) -> PasswordCredential | None:
        return self.session.get(PasswordCredential, user_id)

    def add_user_and_credential(
        self, user: User, credential: PasswordCredential
    ) -> tuple[User, PasswordCredential]:
        self.session.add_all([user, credential])
        self.session.flush()
        return user, credential

    def add_user(self, user: User) -> User:
        self.session.add(user)
        self.session.flush()
        return user

    def add_credential(self, credential: PasswordCredential) -> PasswordCredential:
        self.session.add(credential)
        self.session.flush()
        return credential

    def add_session(self, authentication_session: AuthenticationSession) -> AuthenticationSession:
        self.session.add(authentication_session)
        self.session.flush()
        return authentication_session

    def get_session(self, session_id: UUID, user_id: UUID) -> AuthenticationSession | None:
        return self.session.scalar(
            select(AuthenticationSession).where(
                AuthenticationSession.id == session_id,
                AuthenticationSession.user_id == user_id,
            )
        )

    def resolve_active_session(
        self, session_id: UUID, user_id: UUID, now: datetime
    ) -> tuple[User, AuthenticationSession] | None:
        row = self.session.execute(
            select(User, AuthenticationSession)
            .join(AuthenticationSession, AuthenticationSession.user_id == User.id)
            .where(
                User.id == user_id,
                User.is_active.is_(True),
                AuthenticationSession.id == session_id,
                AuthenticationSession.revoked_at.is_(None),
                AuthenticationSession.expires_at > now,
            )
        ).one_or_none()
        return None if row is None else (row[0], row[1])

    def revoke_session(
        self,
        authentication_session: AuthenticationSession,
        *,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> bool:
        if authentication_session.revoked_at is not None:
            return False
        authentication_session.revoked_at = now
        authentication_session.revocation_reason = reason
        self.session.flush()
        return True

    def append_audit(
        self,
        *,
        action: SecurityAction,
        outcome: AuditOutcome,
        reason_code: str,
        request_id: str,
        resource_type: str,
        actor_user_id: UUID | None = None,
        organization_id: UUID | None = None,
        project_id: UUID | None = None,
        resource_id: UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SecurityAuditEvent:
        safe_metadata = {
            key: value for key, value in (metadata or {}).items() if key in AUDIT_METADATA_ALLOWLIST
        }
        event = SecurityAuditEvent(
            actor_user_id=actor_user_id,
            organization_id=organization_id,
            project_id=project_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            reason_code=reason_code,
            request_id=request_id[:100],
            metadata_json=safe_metadata,
        )
        self.session.add(event)
        self.session.flush()
        return event


class TenancyRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_organizations(self, user_id: UUID) -> list[Organization]:
        return list(
            self.session.scalars(
                select(Organization)
                .join(
                    OrganizationMembership,
                    OrganizationMembership.organization_id == Organization.id,
                )
                .where(OrganizationMembership.user_id == user_id)
                .order_by(Organization.name, Organization.id)
            )
        )

    def get_organization_context(
        self, organization_id: UUID, user_id: UUID
    ) -> tuple[Organization, OrganizationMembership] | None:
        row = self.session.execute(
            select(Organization, OrganizationMembership)
            .join(
                OrganizationMembership,
                OrganizationMembership.organization_id == Organization.id,
            )
            .where(
                Organization.id == organization_id,
                OrganizationMembership.user_id == user_id,
            )
        ).one_or_none()
        return None if row is None else (row[0], row[1])

    def list_projects(self, user_id: UUID) -> list[Project]:
        return list(
            self.session.scalars(
                select(Project)
                .join(
                    OrganizationMembership,
                    OrganizationMembership.organization_id == Project.organization_id,
                )
                .outerjoin(
                    ProjectMembership,
                    (ProjectMembership.project_id == Project.id)
                    & (ProjectMembership.user_id == user_id),
                )
                .where(
                    OrganizationMembership.user_id == user_id,
                    or_(
                        OrganizationMembership.role == OrganizationRole.OWNER,
                        ProjectMembership.id.is_not(None),
                    ),
                )
                .distinct()
                .order_by(Project.name, Project.id)
            )
        )

    def get_project_context(
        self, project_id: UUID, user_id: UUID
    ) -> tuple[Project, OrganizationRole, ProjectRole | None] | None:
        row = self.session.execute(
            select(Project, OrganizationMembership.role, ProjectMembership.role)
            .join(
                OrganizationMembership,
                OrganizationMembership.organization_id == Project.organization_id,
            )
            .outerjoin(
                ProjectMembership,
                (ProjectMembership.project_id == Project.id)
                & (ProjectMembership.user_id == user_id),
            )
            .where(
                Project.id == project_id,
                OrganizationMembership.user_id == user_id,
                or_(
                    OrganizationMembership.role == OrganizationRole.OWNER,
                    ProjectMembership.id.is_not(None),
                ),
            )
        ).one_or_none()
        return None if row is None else (row[0], row[1], row[2])

    def get_organization_membership(
        self, organization_id: UUID, user_id: UUID
    ) -> OrganizationMembership | None:
        return self.session.scalar(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.user_id == user_id,
            )
        )

    def get_project_membership(self, project_id: UUID, user_id: UUID) -> ProjectMembership | None:
        return self.session.scalar(
            select(ProjectMembership).where(
                ProjectMembership.project_id == project_id,
                ProjectMembership.user_id == user_id,
            )
        )

    def lock_organization(self, organization_id: UUID) -> Organization | None:
        return self.session.scalar(
            select(Organization).where(Organization.id == organization_id).with_for_update()
        )

    def active_owner_count(self, organization_id: UUID) -> int:
        return int(
            self.session.scalar(
                select(func.count())
                .select_from(OrganizationMembership)
                .join(User, User.id == OrganizationMembership.user_id)
                .where(
                    OrganizationMembership.organization_id == organization_id,
                    OrganizationMembership.role == OrganizationRole.OWNER,
                    User.is_active.is_(True),
                )
            )
            or 0
        )

    def add_organization(self, organization: Organization) -> Organization:
        self.session.add(organization)
        self.session.flush()
        return organization

    def add_organization_membership(
        self, membership: OrganizationMembership
    ) -> OrganizationMembership:
        self.session.add(membership)
        self.session.flush()
        return membership

    def add_project(self, project: Project) -> Project:
        self.session.add(project)
        self.session.flush()
        return project

    def add_project_membership(self, membership: ProjectMembership) -> ProjectMembership:
        self.session.add(membership)
        self.session.flush()
        return membership

    def delete(self, entity: Any) -> None:
        self.session.delete(entity)
        self.session.flush()
