from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.config import Settings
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
    User,
)
from evidenceos.persistence.security_repositories import SecurityRepository, TenancyRepository
from evidenceos.persistence.session import unit_of_work
from evidenceos.security.clock import Clock, SystemClock
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import (
    AuthenticationFailed,
    LastOwnerViolation,
    PermissionDenied,
    RegistrationConflict,
    RegistrationDisabled,
    ResourceNotFound,
)
from evidenceos.security.passwords import CredentialInputError, PasswordService, normalize_email
from evidenceos.security.policy import Permission, is_allowed
from evidenceos.security.tokens import TokenService, TokenValidationError


@dataclass(frozen=True)
class IssuedToken:
    access_token: str
    expires_in: int


class AuditService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def record(self, **values: Any) -> None:
        with unit_of_work(self._factory) as session:
            SecurityRepository(session).append_audit(**values)


class AuthenticationService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        clock: Clock | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.clock = clock or SystemClock()
        self.passwords = PasswordService(settings.password_min_length, settings.password_max_length)
        self.tokens = TokenService(
            secret=settings.auth_signing_secret.get_secret_value(),
            algorithm=settings.jwt_algorithm,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            lifetime_seconds=settings.access_token_lifetime_seconds,
            clock_skew_seconds=settings.auth_clock_skew_seconds,
            clock=self.clock,
        )
        self.audit = AuditService(factory)

    def register(self, *, email: str, display_name: str, password: str, request_id: str) -> User:
        if not self.settings.registration_enabled:
            self.audit.record(
                action=SecurityAction.REGISTER,
                outcome=AuditOutcome.FAILURE,
                reason_code="registration_disabled",
                request_id=request_id,
                resource_type="user",
            )
            raise RegistrationDisabled
        try:
            normalized_email = normalize_email(email)
            password_hash = self.passwords.hash(password)
        except CredentialInputError:
            self.audit.record(
                action=SecurityAction.REGISTER,
                outcome=AuditOutcome.FAILURE,
                reason_code="invalid_registration_input",
                request_id=request_id,
                resource_type="user",
            )
            raise

        try:
            with unit_of_work(self.factory) as session:
                repository = SecurityRepository(session)
                if repository.find_user_by_email(normalized_email) is not None:
                    repository.append_audit(
                        action=SecurityAction.REGISTER,
                        outcome=AuditOutcome.FAILURE,
                        reason_code="registration_conflict",
                        request_id=request_id,
                        resource_type="user",
                    )
                    conflict = True
                    user = None
                else:
                    conflict = False
                    user = repository.add_user(
                        User(email=normalized_email, display_name=display_name.strip())
                    )
                    repository.add_credential(
                        PasswordCredential(user_id=user.id, password_hash=password_hash)
                    )
                    repository.append_audit(
                        actor_user_id=user.id,
                        action=SecurityAction.REGISTER,
                        outcome=AuditOutcome.SUCCESS,
                        reason_code="registered",
                        request_id=request_id,
                        resource_type="user",
                        resource_id=user.id,
                    )
            if conflict or user is None:
                raise RegistrationConflict
            return user
        except IntegrityError as exc:
            self.audit.record(
                action=SecurityAction.REGISTER,
                outcome=AuditOutcome.FAILURE,
                reason_code="registration_conflict",
                request_id=request_id,
                resource_type="user",
            )
            raise RegistrationConflict from exc

    def login(self, *, email: str, password: str, request_id: str) -> IssuedToken:
        try:
            normalized_email = normalize_email(email)
        except CredentialInputError:
            normalized_email = "invalid@example.invalid"

        failed = False
        with unit_of_work(self.factory) as session:
            repository = SecurityRepository(session)
            user = repository.find_user_by_email(normalized_email)
            credential = None if user is None else repository.get_credential(user.id)
            if credential is None:
                self.passwords.verify_unknown(password)
                verification_valid = False
            else:
                verification = self.passwords.verify(password, credential.password_hash)
                verification_valid = verification.valid
                if verification.replacement_hash is not None:
                    credential.password_hash = verification.replacement_hash
            if user is None or not verification_valid or not user.is_active:
                repository.append_audit(
                    actor_user_id=None if user is None else user.id,
                    action=SecurityAction.LOGIN,
                    outcome=AuditOutcome.FAILURE,
                    reason_code="invalid_credentials",
                    request_id=request_id,
                    resource_type="authentication_session",
                )
                failed = True
                issued = None
            else:
                session_id = uuid4()
                token, claims = self.tokens.issue(user_id=user.id, session_id=session_id)
                expires_at = datetime.fromtimestamp(claims.expires_at, tz=UTC)
                repository.add_session(
                    AuthenticationSession(
                        id=session_id,
                        user_id=user.id,
                        expires_at=expires_at,
                        client_metadata={},
                    )
                )
                repository.append_audit(
                    actor_user_id=user.id,
                    action=SecurityAction.LOGIN,
                    outcome=AuditOutcome.SUCCESS,
                    reason_code="authenticated",
                    request_id=request_id,
                    resource_type="authentication_session",
                    resource_id=session_id,
                )
                issued = IssuedToken(token, self.settings.access_token_lifetime_seconds)
        if failed or issued is None:
            raise AuthenticationFailed
        return issued

    def resolve(self, token: str, *, request_id: str) -> AuthenticatedPrincipal:
        try:
            claims = self.tokens.decode(token)
        except TokenValidationError as exc:
            self.audit.record(
                action=SecurityAction.TOKEN_REJECTED,
                outcome=AuditOutcome.FAILURE,
                reason_code=exc.reason_code,
                request_id=request_id,
                resource_type="authentication_session",
            )
            raise AuthenticationFailed from exc
        with self.factory() as session:
            repository = SecurityRepository(session)
            resolved = repository.resolve_active_session(
                claims.session_id, claims.subject, self.clock.now()
            )
            known_actor = repository.get_user(claims.subject)
        if resolved is None:
            self.audit.record(
                actor_user_id=None if known_actor is None else known_actor.id,
                action=SecurityAction.TOKEN_REJECTED,
                outcome=AuditOutcome.FAILURE,
                reason_code="inactive_or_revoked_session",
                request_id=request_id,
                resource_type="authentication_session",
                resource_id=claims.session_id,
            )
            raise AuthenticationFailed
        user, authentication_session = resolved
        return AuthenticatedPrincipal(
            user_id=user.id,
            session_id=authentication_session.id,
            email=user.email,
            display_name=user.display_name,
            created_at=user.created_at,
        )

    def logout(self, principal: AuthenticatedPrincipal, *, request_id: str) -> None:
        with unit_of_work(self.factory) as session:
            repository = SecurityRepository(session)
            authentication_session = repository.get_session(principal.session_id, principal.user_id)
            if authentication_session is not None:
                repository.revoke_session(
                    authentication_session,
                    now=self.clock.now(),
                    reason=SessionRevocationReason.USER_LOGOUT,
                )
            repository.append_audit(
                actor_user_id=principal.user_id,
                action=SecurityAction.LOGOUT,
                outcome=AuditOutcome.SUCCESS,
                reason_code="session_revoked",
                request_id=request_id,
                resource_type="authentication_session",
                resource_id=principal.session_id,
            )


class TenancyService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self.factory = factory
        self.audit = AuditService(factory)

    def create_organization(
        self,
        principal: AuthenticatedPrincipal,
        *,
        name: str,
        slug: str,
        request_id: str,
    ) -> Organization:
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            organization = repository.add_organization(Organization(name=name, slug=slug))
            repository.add_organization_membership(
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=principal.user_id,
                    role=OrganizationRole.OWNER,
                )
            )
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=organization.id,
                action=SecurityAction.CREATE_ORGANIZATION,
                outcome=AuditOutcome.SUCCESS,
                reason_code="created",
                request_id=request_id,
                resource_type="organization",
                resource_id=organization.id,
            )
            return organization

    def list_organizations(self, principal: AuthenticatedPrincipal) -> list[Organization]:
        with self.factory() as session:
            return TenancyRepository(session).list_organizations(principal.user_id)

    def organization_role(
        self, principal: AuthenticatedPrincipal, organization_id: UUID, *, request_id: str
    ) -> OrganizationRole:
        with self.factory() as session:
            context = TenancyRepository(session).get_organization_context(
                organization_id, principal.user_id
            )
        if context is None:
            self._deny_not_found(principal, organization_id, None, request_id)
        assert context is not None
        return context[1].role

    def get_organization(
        self, principal: AuthenticatedPrincipal, organization_id: UUID, *, request_id: str
    ) -> Organization:
        with self.factory() as session:
            context = TenancyRepository(session).get_organization_context(
                organization_id, principal.user_id
            )
        if context is None:
            self._deny_not_found(principal, organization_id, None, request_id)
        assert context is not None
        return context[0]

    def update_organization(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        *,
        name: str,
        request_id: str,
    ) -> Organization:
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            context = repository.get_organization_context(organization_id, principal.user_id)
            if context is None:
                missing = True
                forbidden = False
                organization = None
            else:
                organization, membership = context
                missing = False
                forbidden = not is_allowed(
                    Permission.UPDATE_ORGANIZATION, organization_role=membership.role
                )
                if not forbidden:
                    organization.name = name
                    SecurityRepository(session).append_audit(
                        actor_user_id=principal.user_id,
                        organization_id=organization.id,
                        action=SecurityAction.UPDATE_ORGANIZATION,
                        outcome=AuditOutcome.SUCCESS,
                        reason_code="updated",
                        request_id=request_id,
                        resource_type="organization",
                        resource_id=organization.id,
                    )
        if missing:
            self._deny_not_found(principal, organization_id, None, request_id)
        if forbidden:
            self._deny_forbidden(principal, organization_id, None, request_id)
        assert organization is not None
        return organization

    def add_organization_member(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        *,
        user_id: UUID,
        role: OrganizationRole,
        request_id: str,
    ) -> OrganizationMembership:
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            self._require_owner(session, repository, principal, organization_id, request_id)
            if SecurityRepository(session).get_user(user_id) is None:
                raise ResourceNotFound
            membership = repository.add_organization_membership(
                OrganizationMembership(organization_id=organization_id, user_id=user_id, role=role)
            )
            self._audit_membership(
                session,
                principal,
                organization_id,
                None,
                membership.user_id,
                SecurityAction.ADD_ORGANIZATION_MEMBER,
                role.value,
                request_id,
            )
            return membership

    def change_organization_member(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        user_id: UUID,
        *,
        role: OrganizationRole,
        request_id: str,
    ) -> OrganizationMembership:
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            self._require_owner(session, repository, principal, organization_id, request_id)
            membership = repository.get_organization_membership(organization_id, user_id)
            if membership is None:
                raise ResourceNotFound
            if membership.role == OrganizationRole.OWNER and role != OrganizationRole.OWNER:
                self._protect_last_owner(repository, organization_id)
            membership.role = role
            self._audit_membership(
                session,
                principal,
                organization_id,
                None,
                user_id,
                SecurityAction.CHANGE_ORGANIZATION_MEMBER,
                role.value,
                request_id,
            )
            return membership

    def remove_organization_member(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        user_id: UUID,
        *,
        request_id: str,
    ) -> None:
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            self._require_owner(session, repository, principal, organization_id, request_id)
            membership = repository.get_organization_membership(organization_id, user_id)
            if membership is None:
                raise ResourceNotFound
            if membership.role == OrganizationRole.OWNER:
                self._protect_last_owner(repository, organization_id)
            repository.delete(membership)
            self._audit_membership(
                session,
                principal,
                organization_id,
                None,
                user_id,
                SecurityAction.REMOVE_ORGANIZATION_MEMBER,
                membership.role.value,
                request_id,
            )

    def create_project(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        *,
        name: str,
        slug: str,
        request_id: str,
    ) -> Project:
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            self._require_owner(session, repository, principal, organization_id, request_id)
            project = repository.add_project(
                Project(organization_id=organization_id, name=name, slug=slug)
            )
            repository.add_project_membership(
                ProjectMembership(
                    organization_id=organization_id,
                    project_id=project.id,
                    user_id=principal.user_id,
                    role=ProjectRole.EDITOR,
                )
            )
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=organization_id,
                project_id=project.id,
                action=SecurityAction.CREATE_PROJECT,
                outcome=AuditOutcome.SUCCESS,
                reason_code="created_with_editor_membership",
                request_id=request_id,
                resource_type="project",
                resource_id=project.id,
            )
            return project

    def list_projects(self, principal: AuthenticatedPrincipal) -> list[Project]:
        with self.factory() as session:
            return TenancyRepository(session).list_projects(principal.user_id)

    def project_access(
        self, principal: AuthenticatedPrincipal, project_id: UUID, *, request_id: str
    ) -> tuple[OrganizationRole, ProjectRole | None]:
        with self.factory() as session:
            context = TenancyRepository(session).get_project_context(project_id, principal.user_id)
        if context is None:
            self._deny_not_found(principal, None, project_id, request_id)
        assert context is not None
        return context[1], context[2]

    def get_project(
        self, principal: AuthenticatedPrincipal, project_id: UUID, *, request_id: str
    ) -> Project:
        return self._project_with_permission(
            principal, project_id, Permission.READ_PROJECT, request_id=request_id
        )

    def get_project_in_organization(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        project_id: UUID,
        *,
        request_id: str,
    ) -> Project:
        project = self.get_project(principal, project_id, request_id=request_id)
        if project.organization_id != organization_id:
            self._deny_not_found(principal, None, project_id, request_id)
        return project

    def update_project(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        name: str,
        request_id: str,
    ) -> Project:
        project = self._project_with_permission(
            principal, project_id, Permission.UPDATE_PROJECT, request_id=request_id
        )
        with unit_of_work(self.factory) as session:
            persisted = session.get(Project, project.id)
            assert persisted is not None
            persisted.name = name
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=persisted.organization_id,
                project_id=persisted.id,
                action=SecurityAction.UPDATE_PROJECT,
                outcome=AuditOutcome.SUCCESS,
                reason_code="updated",
                request_id=request_id,
                resource_type="project",
                resource_id=persisted.id,
            )
            return persisted

    def add_project_member(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        user_id: UUID,
        role: ProjectRole,
        request_id: str,
    ) -> ProjectMembership:
        project = self._project_with_permission(
            principal, project_id, Permission.MANAGE_PROJECT_MEMBERSHIP, request_id=request_id
        )
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            if repository.get_organization_membership(project.organization_id, user_id) is None:
                raise ResourceNotFound
            membership = repository.add_project_membership(
                ProjectMembership(
                    organization_id=project.organization_id,
                    project_id=project.id,
                    user_id=user_id,
                    role=role,
                )
            )
            self._audit_membership(
                session,
                principal,
                project.organization_id,
                project.id,
                user_id,
                SecurityAction.ADD_PROJECT_MEMBER,
                role.value,
                request_id,
            )
            return membership

    def change_project_member(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        user_id: UUID,
        *,
        role: ProjectRole,
        request_id: str,
    ) -> ProjectMembership:
        project = self._project_with_permission(
            principal, project_id, Permission.MANAGE_PROJECT_MEMBERSHIP, request_id=request_id
        )
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            membership = repository.get_project_membership(project.id, user_id)
            if membership is None:
                raise ResourceNotFound
            membership.role = role
            self._audit_membership(
                session,
                principal,
                project.organization_id,
                project.id,
                user_id,
                SecurityAction.CHANGE_PROJECT_MEMBER,
                role.value,
                request_id,
            )
            return membership

    def remove_project_member(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        user_id: UUID,
        *,
        request_id: str,
    ) -> None:
        project = self._project_with_permission(
            principal, project_id, Permission.MANAGE_PROJECT_MEMBERSHIP, request_id=request_id
        )
        with unit_of_work(self.factory) as session:
            repository = TenancyRepository(session)
            membership = repository.get_project_membership(project.id, user_id)
            if membership is None:
                raise ResourceNotFound
            role = membership.role.value
            repository.delete(membership)
            self._audit_membership(
                session,
                principal,
                project.organization_id,
                project.id,
                user_id,
                SecurityAction.REMOVE_PROJECT_MEMBER,
                role,
                request_id,
            )

    def _project_with_permission(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        permission: Permission,
        *,
        request_id: str,
    ) -> Project:
        with self.factory() as session:
            context = TenancyRepository(session).get_project_context(project_id, principal.user_id)
        if context is None:
            self._deny_not_found(principal, None, project_id, request_id)
        assert context is not None
        project, organization_role, project_role = context
        if not is_allowed(
            permission,
            organization_role=organization_role,
            project_role=project_role,
        ):
            self._deny_forbidden(principal, project.organization_id, project.id, request_id)
        return project

    def _require_owner(
        self,
        session: Session,
        repository: TenancyRepository,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        request_id: str,
    ) -> None:
        context = repository.get_organization_context(organization_id, principal.user_id)
        if context is None:
            self._deny_not_found(principal, organization_id, None, request_id)
        assert context is not None
        if not is_allowed(
            Permission.MANAGE_ORGANIZATION_MEMBERSHIP,
            organization_role=context[1].role,
        ):
            self._deny_forbidden(principal, organization_id, None, request_id)

    @staticmethod
    def _protect_last_owner(repository: TenancyRepository, organization_id: UUID) -> None:
        if repository.lock_organization(organization_id) is None:
            raise ResourceNotFound
        if repository.active_owner_count(organization_id) <= 1:
            raise LastOwnerViolation

    @staticmethod
    def _audit_membership(
        session: Session,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        project_id: UUID | None,
        user_id: UUID,
        action: SecurityAction,
        role: str,
        request_id: str,
    ) -> None:
        SecurityRepository(session).append_audit(
            actor_user_id=principal.user_id,
            organization_id=organization_id,
            project_id=project_id,
            action=action,
            outcome=AuditOutcome.SUCCESS,
            reason_code="membership_changed",
            request_id=request_id,
            resource_type="membership",
            resource_id=user_id,
            metadata={"target_role": role},
        )

    def _deny_not_found(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID | None,
        project_id: UUID | None,
        request_id: str,
    ) -> None:
        self.audit.record(
            actor_user_id=principal.user_id,
            organization_id=None,
            project_id=None,
            action=SecurityAction.AUTHORIZATION_DENIED,
            outcome=AuditOutcome.DENIED,
            reason_code="resource_not_found_or_cross_tenant",
            request_id=request_id,
            resource_type="project" if project_id else "organization",
            resource_id=project_id or organization_id,
        )
        raise ResourceNotFound

    def _deny_forbidden(
        self,
        principal: AuthenticatedPrincipal,
        organization_id: UUID | None,
        project_id: UUID | None,
        request_id: str,
    ) -> None:
        self.audit.record(
            actor_user_id=principal.user_id,
            organization_id=organization_id,
            project_id=project_id,
            action=SecurityAction.AUTHORIZATION_DENIED,
            outcome=AuditOutcome.DENIED,
            reason_code="permission_denied",
            request_id=request_id,
            resource_type="project" if project_id else "organization",
            resource_id=project_id or organization_id,
        )
        raise PermissionDenied
