"""Transactional relational deletion with retryable, idempotent object cleanup."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.config import Settings
from evidenceos.domain.enums import AuditOutcome, MessageRole, OrganizationRole, SecurityAction
from evidenceos.intake.services import IntakeService
from evidenceos.intake.storage import ObjectStorage, ObjectStorageError
from evidenceos.persistence.intake_repositories import IntakeRepository
from evidenceos.persistence.models import (
    Conversation,
    DeletionTask,
    DocumentVersion,
    Message,
    Project,
    Requirement,
    RequirementEvidence,
    ReviewEvent,
)
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import unit_of_work
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import PermissionDenied, ResourceNotFound
from evidenceos.security.policy import Permission

REDACTED_ANSWER = "This answer is unavailable because project evidence was deleted."


class DeletionService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        storage: ObjectStorage,
        intake: IntakeService,
    ) -> None:
        self.settings, self.factory, self.storage, self.intake = settings, factory, storage, intake

    def delete_version(
        self, principal: AuthenticatedPrincipal, version_id: UUID, *, request_id: str
    ) -> DeletionTask:
        with unit_of_work(self.factory) as session:
            version = session.scalar(
                select(DocumentVersion).where(DocumentVersion.id == version_id).with_for_update()
            )
            if version is None:
                raise ResourceNotFound
            self.intake._authorize(
                IntakeRepository(session),
                principal,
                version.project_id,
                Permission.EDIT_PROJECT_CONTENT,
                request_id=request_id,
            )
            project = session.scalar(
                select(Project).where(Project.id == version.project_id).with_for_update()
            )
            if project is None:
                raise ResourceNotFound
            task = DeletionTask(
                actor_user_id=principal.user_id,
                organization_id=version.organization_id,
                project_id=version.project_id,
                target_kind="document_version",
                target_id=version.id,
                object_keys_json=[version.storage_key],
            )
            session.add(task)
            session.flush()
            self._purge_project_answer_cache(session, version.organization_id, version.project_id)
            session.execute(
                text("SELECT set_config('evidenceos.deleting_version_id', :version_id, true)"),
                {"version_id": str(version.id)},
            )
            session.execute(
                delete(ReviewEvent).where(
                    ReviewEvent.organization_id == version.organization_id,
                    ReviewEvent.project_id == version.project_id,
                    ReviewEvent.requirement_id.in_(
                        select(Requirement.id).where(Requirement.document_version_id == version.id)
                    ),
                )
            )
            affected = select(RequirementEvidence.requirement_id).where(
                RequirementEvidence.organization_id == version.organization_id,
                RequirementEvidence.project_id == version.project_id,
                RequirementEvidence.document_version_id == version.id,
            )
            session.execute(
                delete(Requirement).where(
                    Requirement.organization_id == version.organization_id,
                    Requirement.project_id == version.project_id,
                    (Requirement.document_version_id == version.id) | Requirement.id.in_(affected),
                )
            )
            session.execute(delete(DocumentVersion).where(DocumentVersion.id == version.id))
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=version.organization_id,
                project_id=version.project_id,
                action=SecurityAction.DELETE_DOCUMENT_VERSION,
                outcome=AuditOutcome.SUCCESS,
                reason_code="relational_evidence_removed",
                request_id=request_id,
                resource_type="document_version",
                resource_id=version.id,
            )
            task_id = task.id
        return self.cleanup(task_id)

    def delete_project(
        self, principal: AuthenticatedPrincipal, project_id: UUID, *, request_id: str
    ) -> DeletionTask:
        with unit_of_work(self.factory) as session:
            project = session.scalar(
                select(Project).where(Project.id == project_id).with_for_update()
            )
            if project is None:
                raise ResourceNotFound
            context = IntakeRepository(session).project_context(project.id, principal.user_id)
            if context is None:
                raise ResourceNotFound
            if context[1] != OrganizationRole.OWNER:
                raise PermissionDenied
            keys = list(
                session.scalars(
                    select(DocumentVersion.storage_key).where(
                        DocumentVersion.organization_id == project.organization_id,
                        DocumentVersion.project_id == project.id,
                    )
                )
            )
            task = DeletionTask(
                actor_user_id=principal.user_id,
                organization_id=project.organization_id,
                project_id=project.id,
                target_kind="project",
                target_id=project.id,
                object_keys_json=keys,
            )
            session.add(task)
            session.flush()
            self._purge_project_answer_cache(session, project.organization_id, project.id)
            session.execute(
                text("SELECT set_config('evidenceos.deleting_project_id', :project_id, true)"),
                {"project_id": str(project.id)},
            )
            session.execute(
                delete(ReviewEvent).where(
                    ReviewEvent.organization_id == project.organization_id,
                    ReviewEvent.project_id == project.id,
                )
            )
            session.execute(
                delete(RequirementEvidence).where(
                    RequirementEvidence.organization_id == project.organization_id,
                    RequirementEvidence.project_id == project.id,
                )
            )
            session.execute(
                delete(Requirement).where(
                    Requirement.organization_id == project.organization_id,
                    Requirement.project_id == project.id,
                )
            )
            session.execute(
                update(Message)
                .where(
                    Message.organization_id == project.organization_id,
                    Message.project_id == project.id,
                )
                .values(reply_to_message_id=None)
            )
            session.execute(
                delete(Conversation).where(
                    Conversation.organization_id == project.organization_id,
                    Conversation.project_id == project.id,
                )
            )
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=project.organization_id,
                project_id=project.id,
                action=SecurityAction.DELETE_PROJECT,
                outcome=AuditOutcome.SUCCESS,
                reason_code="relational_project_removed",
                request_id=request_id,
                resource_type="project",
                resource_id=project.id,
            )
            session.execute(delete(Project).where(Project.id == project.id))
            task_id = task.id
        return self.cleanup(task_id)

    @staticmethod
    def _purge_project_answer_cache(
        session: Session, organization_id: UUID, project_id: UUID
    ) -> None:
        session.execute(
            update(Message)
            .where(
                Message.organization_id == organization_id,
                Message.project_id == project_id,
                Message.role == MessageRole.ASSISTANT,
            )
            .values(content=REDACTED_ANSWER)
        )
        for table in (
            "answers",
            "evidence_package_items",
            "evidence_packages",
            "retrieval_hits",
            "retrieval_runs",
            "answer_requests",
            "evaluation_datasets",
        ):
            session.execute(
                text(f"DELETE FROM {table} WHERE organization_id=:org AND project_id=:project"),
                {"org": organization_id, "project": project_id},
            )

    def cleanup(self, task_id: UUID) -> DeletionTask:
        with unit_of_work(self.factory) as session:
            task = session.scalar(
                select(DeletionTask).where(DeletionTask.id == task_id).with_for_update()
            )
            if task is None:
                raise ResourceNotFound
            if task.status != "pending":
                return task
            try:
                for key in task.object_keys_json:
                    self.storage.delete(key)
            except ObjectStorageError:
                task.attempts += 1
                task.last_error_code = "OBJECT_DELETE_UNAVAILABLE"
                if task.attempts >= self.settings.deletion_cleanup_max_attempts:
                    task.status = "failed"
            else:
                task.attempts += 1
                task.object_keys_json = []
                task.status = "completed"
                task.last_error_code = None
                task.completed_at = datetime.now(UTC)
            return task

    def status(self, principal: AuthenticatedPrincipal, task_id: UUID) -> DeletionTask:
        with self.factory() as session:
            task = session.get(DeletionTask, task_id)
            if task is None or task.actor_user_id != principal.user_id:
                raise ResourceNotFound
            return task

    def retry_failed(self, principal: AuthenticatedPrincipal, task_id: UUID) -> DeletionTask:
        with unit_of_work(self.factory) as session:
            task = session.scalar(
                select(DeletionTask).where(DeletionTask.id == task_id).with_for_update()
            )
            if task is None or task.actor_user_id != principal.user_id:
                raise ResourceNotFound
            if task.status == "failed":
                task.status = "pending"
                task.attempts = 0
                task.last_error_code = None
            elif task.status == "completed":
                return task
            task_id = task.id
        return self.cleanup(task_id)

    def process_pending(self, *, limit: int = 20) -> int:
        now = datetime.now(UTC)
        with self.factory() as session:
            candidates = list(
                session.scalars(
                    select(DeletionTask)
                    .where(DeletionTask.status == "pending")
                    .order_by(DeletionTask.created_at)
                    .limit(limit)
                )
            )
            due = [
                item.id
                for item in candidates
                if item.updated_at + timedelta(seconds=min(2**item.attempts, 60)) <= now
            ]
        for task_id in due:
            self.cleanup(task_id)
        return len(due)

    def prune_completed(self) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=self.settings.deletion_record_retention_days)
        with unit_of_work(self.factory) as session:
            tasks = session.execute(
                delete(DeletionTask).where(
                    DeletionTask.status == "completed", DeletionTask.completed_at < cutoff
                )
            )
            return tasks.rowcount or 0
