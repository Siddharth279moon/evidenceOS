from __future__ import annotations

# FastAPI intentionally declares dependency providers as default values.
# ruff: noqa: B008
import re
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel

from evidenceos.config import Settings
from evidenceos.domain.enums import OrganizationRole, ProjectRole
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import AuthenticationFailed
from evidenceos.security.policy import Permission, is_allowed
from evidenceos.security.schemas import (
    LogoutResponse,
    OrganizationCreate,
    OrganizationMemberCreate,
    OrganizationMemberResponse,
    OrganizationMemberUpdate,
    OrganizationResponse,
    OrganizationUpdate,
    ProjectCreate,
    ProjectMemberCreate,
    ProjectMemberResponse,
    ProjectMemberUpdate,
    ProjectResponse,
    ProjectUpdate,
    RegistrationRequest,
    TokenResponse,
    UserResponse,
)
from evidenceos.security.services import AuthenticationService, TenancyService

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")
bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class SecurityServices:
    settings: Settings
    authentication: AuthenticationService
    tenancy: TenancyService


class ProjectAccessResponse(BaseModel):
    organization_role: OrganizationRole
    project_role: ProjectRole | None
    can_create_project: bool
    can_edit_content: bool
    can_review_requirements: bool


class OrganizationAccessResponse(BaseModel):
    role: OrganizationRole
    can_create_project: bool


def request_id(request: Request) -> str:
    supplied = request.headers.get("X-Request-ID", "")
    return supplied if REQUEST_ID_PATTERN.fullmatch(supplied) else str(uuid4())


def build_principal_dependency(
    services: SecurityServices,
) -> Callable[..., AuthenticatedPrincipal]:
    def principal_dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> AuthenticatedPrincipal:
        correlation_id = request_id(request)
        if credentials is None or credentials.scheme.casefold() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid authentication credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            return services.authentication.resolve(
                credentials.credentials, request_id=correlation_id
            )
        except AuthenticationFailed as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid authentication credentials",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

    return principal_dependency


def build_security_router(services: SecurityServices) -> APIRouter:
    router = APIRouter()
    principal_dependency = build_principal_dependency(services)

    @router.post(
        "/auth/register",
        response_model=UserResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["authentication"],
    )
    def register(payload: RegistrationRequest, request: Request) -> UserResponse:
        user = services.authentication.register(
            email=str(payload.email),
            display_name=payload.display_name,
            password=payload.password,
            request_id=request_id(request),
        )
        return UserResponse.model_validate(user)

    @router.post("/auth/token", response_model=TokenResponse, tags=["authentication"])
    def token(
        request: Request,
        form: OAuth2PasswordRequestForm = Depends(),
    ) -> TokenResponse:
        try:
            issued = services.authentication.login(
                email=form.username,
                password=form.password,
                request_id=request_id(request),
            )
        except AuthenticationFailed as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid credentials",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        return TokenResponse(
            access_token=issued.access_token,
            expires_in=issued.expires_in,
        )

    @router.post("/auth/logout", response_model=LogoutResponse, tags=["authentication"])
    def logout(
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> LogoutResponse:
        services.authentication.logout(principal, request_id=request_id(request))
        return LogoutResponse()

    @router.get("/auth/me", response_model=UserResponse, tags=["authentication"])
    def me(
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> UserResponse:
        return UserResponse(
            id=principal.user_id,
            email=principal.email,
            display_name=principal.display_name,
            created_at=principal.created_at,
        )

    @router.post(
        "/organizations",
        response_model=OrganizationResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["organizations"],
    )
    def create_organization(
        payload: OrganizationCreate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> OrganizationResponse:
        return OrganizationResponse.model_validate(
            services.tenancy.create_organization(
                principal,
                name=payload.name,
                slug=payload.slug,
                request_id=request_id(request),
            )
        )

    @router.get("/organizations", response_model=list[OrganizationResponse], tags=["organizations"])
    def list_organizations(
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[OrganizationResponse]:
        return [
            OrganizationResponse.model_validate(item)
            for item in services.tenancy.list_organizations(principal)
        ]

    @router.get(
        "/organizations/{organization_id}",
        response_model=OrganizationResponse,
        tags=["organizations"],
    )
    def get_organization(
        organization_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> OrganizationResponse:
        return OrganizationResponse.model_validate(
            services.tenancy.get_organization(
                principal, organization_id, request_id=request_id(request)
            )
        )

    @router.get(
        "/organizations/{organization_id}/my-access",
        response_model=OrganizationAccessResponse,
        tags=["organizations"],
    )
    def organization_access(
        organization_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> OrganizationAccessResponse:
        role = services.tenancy.organization_role(
            principal, organization_id, request_id=request_id(request)
        )
        return OrganizationAccessResponse(
            role=role,
            can_create_project=is_allowed(Permission.CREATE_PROJECT, organization_role=role),
        )

    @router.patch(
        "/organizations/{organization_id}",
        response_model=OrganizationResponse,
        tags=["organizations"],
    )
    def update_organization(
        organization_id: UUID,
        payload: OrganizationUpdate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> OrganizationResponse:
        return OrganizationResponse.model_validate(
            services.tenancy.update_organization(
                principal,
                organization_id,
                name=payload.name,
                request_id=request_id(request),
            )
        )

    @router.post(
        "/organizations/{organization_id}/members",
        response_model=OrganizationMemberResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["organizations"],
    )
    def add_organization_member(
        organization_id: UUID,
        payload: OrganizationMemberCreate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> OrganizationMemberResponse:
        return OrganizationMemberResponse.model_validate(
            services.tenancy.add_organization_member(
                principal,
                organization_id,
                user_id=payload.user_id,
                role=payload.role,
                request_id=request_id(request),
            )
        )

    @router.patch(
        "/organizations/{organization_id}/members/{user_id}",
        response_model=OrganizationMemberResponse,
        tags=["organizations"],
    )
    def change_organization_member(
        organization_id: UUID,
        user_id: UUID,
        payload: OrganizationMemberUpdate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> OrganizationMemberResponse:
        return OrganizationMemberResponse.model_validate(
            services.tenancy.change_organization_member(
                principal,
                organization_id,
                user_id,
                role=payload.role,
                request_id=request_id(request),
            )
        )

    @router.delete(
        "/organizations/{organization_id}/members/{user_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["organizations"],
    )
    def remove_organization_member(
        organization_id: UUID,
        user_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> Response:
        services.tenancy.remove_organization_member(
            principal, organization_id, user_id, request_id=request_id(request)
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post(
        "/organizations/{organization_id}/projects",
        response_model=ProjectResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["projects"],
    )
    def create_project(
        organization_id: UUID,
        payload: ProjectCreate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ProjectResponse:
        return ProjectResponse.model_validate(
            services.tenancy.create_project(
                principal,
                organization_id,
                name=payload.name,
                slug=payload.slug,
                request_id=request_id(request),
            )
        )

    @router.get("/projects", response_model=list[ProjectResponse], tags=["projects"])
    def list_projects(
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> list[ProjectResponse]:
        return [
            ProjectResponse.model_validate(item)
            for item in services.tenancy.list_projects(principal)
        ]

    @router.get("/projects/{project_id}", response_model=ProjectResponse, tags=["projects"])
    def get_project(
        project_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ProjectResponse:
        return ProjectResponse.model_validate(
            services.tenancy.get_project(principal, project_id, request_id=request_id(request))
        )

    @router.get(
        "/projects/{project_id}/my-access", response_model=ProjectAccessResponse, tags=["projects"]
    )
    def project_access(
        project_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ProjectAccessResponse:
        organization_role, project_role = services.tenancy.project_access(
            principal, project_id, request_id=request_id(request)
        )
        return ProjectAccessResponse(
            organization_role=organization_role,
            project_role=project_role,
            can_create_project=is_allowed(
                Permission.CREATE_PROJECT, organization_role=organization_role
            ),
            can_edit_content=is_allowed(Permission.EDIT_PROJECT_CONTENT, project_role=project_role),
            can_review_requirements=is_allowed(
                Permission.REVIEW_REQUIREMENT, project_role=project_role
            ),
        )

    @router.get(
        "/organizations/{organization_id}/projects/{project_id}",
        response_model=ProjectResponse,
        tags=["projects"],
    )
    def get_project_in_organization(
        organization_id: UUID,
        project_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ProjectResponse:
        return ProjectResponse.model_validate(
            services.tenancy.get_project_in_organization(
                principal,
                organization_id,
                project_id,
                request_id=request_id(request),
            )
        )

    @router.patch("/projects/{project_id}", response_model=ProjectResponse, tags=["projects"])
    def update_project(
        project_id: UUID,
        payload: ProjectUpdate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ProjectResponse:
        return ProjectResponse.model_validate(
            services.tenancy.update_project(
                principal, project_id, name=payload.name, request_id=request_id(request)
            )
        )

    @router.post(
        "/projects/{project_id}/members",
        response_model=ProjectMemberResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["projects"],
    )
    def add_project_member(
        project_id: UUID,
        payload: ProjectMemberCreate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ProjectMemberResponse:
        return ProjectMemberResponse.model_validate(
            services.tenancy.add_project_member(
                principal,
                project_id,
                user_id=payload.user_id,
                role=payload.role,
                request_id=request_id(request),
            )
        )

    @router.patch(
        "/projects/{project_id}/members/{user_id}",
        response_model=ProjectMemberResponse,
        tags=["projects"],
    )
    def change_project_member(
        project_id: UUID,
        user_id: UUID,
        payload: ProjectMemberUpdate,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> ProjectMemberResponse:
        return ProjectMemberResponse.model_validate(
            services.tenancy.change_project_member(
                principal,
                project_id,
                user_id,
                role=payload.role,
                request_id=request_id(request),
            )
        )

    @router.delete(
        "/projects/{project_id}/members/{user_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["projects"],
    )
    def remove_project_member(
        project_id: UUID,
        user_id: UUID,
        request: Request,
        principal: AuthenticatedPrincipal = Depends(principal_dependency),
    ) -> Response:
        services.tenancy.remove_project_member(
            principal, project_id, user_id, request_id=request_id(request)
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router
