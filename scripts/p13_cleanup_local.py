"""Delete only browser-test projects left by an interrupted P13 run."""

from __future__ import annotations

import argparse
from uuid import uuid4

from sqlalchemy import select

from evidenceos.config import Settings
from evidenceos.domain.enums import OrganizationRole
from evidenceos.intake.services import IntakeService
from evidenceos.intake.storage import S3ObjectStorage
from evidenceos.persistence.models import Organization, OrganizationMembership, Project, User
from evidenceos.persistence.session import create_database_engine, create_session_factory
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.deletion import DeletionService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", help="remove matching synthetic projects")
    args = parser.parse_args()
    settings = Settings()
    factory = create_session_factory(
        create_database_engine(settings.postgres_dsn.get_secret_value())
    )
    with factory() as session:
        targets = session.execute(
            select(Project.id, User.id, User.email, User.display_name, User.created_at)
            .join(Organization, Organization.id == Project.organization_id)
            .join(
                OrganizationMembership,
                OrganizationMembership.organization_id == Organization.id,
            )
            .join(User, User.id == OrganizationMembership.user_id)
            .where(
                Organization.name == "P13 disposable",
                Organization.slug.like("p13-%"),
                Project.name == "P13 synthetic review",
                Project.slug.like("p13-%"),
                OrganizationMembership.role == OrganizationRole.OWNER,
                User.email.like("p13-owner-%@example.com"),
            )
        ).all()
    print(f"Matching P13 synthetic projects: {len(targets)}")
    if not args.execute:
        return
    storage = S3ObjectStorage(settings)
    intake = IntakeService(settings, factory, storage)
    deletion = DeletionService(settings, factory, storage, intake)
    for project_id, user_id, email, display_name, created_at in targets:
        principal = AuthenticatedPrincipal(user_id, uuid4(), email, display_name, created_at)
        task = deletion.delete_project(principal, project_id, request_id="p13-local-cleanup")
        print(f"{project_id}: {task.status}")


if __name__ == "__main__":
    main()
