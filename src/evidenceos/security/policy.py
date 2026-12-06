from __future__ import annotations

from enum import StrEnum

from evidenceos.domain.enums import OrganizationRole, ProjectRole


class Permission(StrEnum):
    READ_ORGANIZATION = "read_organization"
    UPDATE_ORGANIZATION = "update_organization"
    MANAGE_ORGANIZATION_MEMBERSHIP = "manage_organization_membership"
    CREATE_PROJECT = "create_project"
    READ_PROJECT = "read_project"
    UPDATE_PROJECT = "update_project"
    MANAGE_PROJECT_MEMBERSHIP = "manage_project_membership"
    READ_PROJECT_CONTENT = "read_project_content"
    EDIT_PROJECT_CONTENT = "edit_project_content"
    REVIEW_REQUIREMENT = "review_requirement"


ORGANIZATION_PERMISSIONS: dict[OrganizationRole, frozenset[Permission]] = {
    OrganizationRole.OWNER: frozenset(
        {
            Permission.READ_ORGANIZATION,
            Permission.UPDATE_ORGANIZATION,
            Permission.MANAGE_ORGANIZATION_MEMBERSHIP,
            Permission.CREATE_PROJECT,
            Permission.READ_PROJECT,
            Permission.MANAGE_PROJECT_MEMBERSHIP,
        }
    ),
    OrganizationRole.MEMBER: frozenset({Permission.READ_ORGANIZATION}),
}

PROJECT_PERMISSIONS: dict[ProjectRole, frozenset[Permission]] = {
    ProjectRole.EDITOR: frozenset(
        {
            Permission.READ_PROJECT,
            Permission.UPDATE_PROJECT,
            Permission.READ_PROJECT_CONTENT,
            Permission.EDIT_PROJECT_CONTENT,
        }
    ),
    ProjectRole.REVIEWER: frozenset(
        {
            Permission.READ_PROJECT,
            Permission.READ_PROJECT_CONTENT,
            Permission.REVIEW_REQUIREMENT,
        }
    ),
    ProjectRole.VIEWER: frozenset({Permission.READ_PROJECT, Permission.READ_PROJECT_CONTENT}),
}


def is_allowed(
    permission: Permission,
    *,
    organization_role: OrganizationRole | None = None,
    project_role: ProjectRole | None = None,
) -> bool:
    organization_grants = (
        ORGANIZATION_PERMISSIONS.get(organization_role, frozenset())
        if organization_role is not None
        else frozenset()
    )
    project_grants = (
        PROJECT_PERMISSIONS.get(project_role, frozenset())
        if project_role is not None
        else frozenset()
    )
    return permission in organization_grants or permission in project_grants
