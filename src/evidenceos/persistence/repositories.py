from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from evidenceos.domain.enums import ProcessingStatus, RunStatus
from evidenceos.domain.errors import InvalidTransitionError
from evidenceos.persistence.base import Base
from evidenceos.persistence.models import (
    Answer,
    Citation,
    Document,
    DocumentVersion,
    EvaluationCase,
    EvaluationDataset,
    EvaluationResult,
    EvaluationRun,
    IngestionJob,
    Organization,
    OrganizationMembership,
    Project,
    ProjectMembership,
    Requirement,
    RequirementEvidence,
    RetrievalHit,
    RetrievalRun,
    ReviewEvent,
    User,
)


class FlushRepository[ModelT: Base]:
    """Base repository that deliberately flushes and never commits."""

    model: type[ModelT]

    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, entity: ModelT) -> ModelT:
        self.session.add(entity)
        self.session.flush()
        return entity


class IdentityRepository[ModelT: Base](FlushRepository[ModelT]):
    def get(self, entity_id: UUID) -> ModelT | None:
        return self.session.get(self.model, entity_id)


class TenantRepository[ModelT: Base](FlushRepository[ModelT]):
    def get(self, entity_id: UUID, *, organization_id: UUID, project_id: UUID) -> ModelT | None:
        return self.session.scalar(
            select(self.model).where(
                self.model.id == entity_id,  # type: ignore[attr-defined]
                self.model.organization_id == organization_id,  # type: ignore[attr-defined]
                self.model.project_id == project_id,  # type: ignore[attr-defined]
            )
        )


class UserRepository(IdentityRepository[User]):
    model = User

    def add_user(self, user: User) -> User:
        return self.add(user)

    def get_user(self, user_id: UUID) -> User | None:
        return self.get(user_id)


class OrganizationRepository(IdentityRepository[Organization]):
    model = Organization


class MembershipRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_organization_membership(
        self, membership: OrganizationMembership
    ) -> OrganizationMembership:
        self.session.add(membership)
        self.session.flush()
        return membership

    def add_project_membership(self, membership: ProjectMembership) -> ProjectMembership:
        self.session.add(membership)
        self.session.flush()
        return membership


class ProjectRepository(FlushRepository[Project]):
    model = Project

    def get(self, entity_id: UUID, *, organization_id: UUID) -> Project | None:
        return self.session.scalar(
            select(Project).where(
                Project.id == entity_id,
                Project.organization_id == organization_id,
            )
        )

    def get_project(self, project_id: UUID, *, organization_id: UUID) -> Project | None:
        return self.get(project_id, organization_id=organization_id)


class DocumentRepository(TenantRepository[Document]):
    model = Document

    def add_document(self, document: Document) -> Document:
        return self.add(document)

    def get_version(
        self, version_id: UUID, *, organization_id: UUID, project_id: UUID
    ) -> DocumentVersion | None:
        return self.session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.id == version_id,
                DocumentVersion.organization_id == organization_id,
                DocumentVersion.project_id == project_id,
            )
        )

    def add_version(self, version: DocumentVersion) -> DocumentVersion:
        self.session.add(version)
        self.session.flush()
        return version

    def transition_version(
        self, version: DocumentVersion, target: ProcessingStatus
    ) -> DocumentVersion:
        allowed = {
            ProcessingStatus.PENDING: {ProcessingStatus.QUEUED, ProcessingStatus.CANCELLED},
            ProcessingStatus.QUEUED: {
                ProcessingStatus.RUNNING,
                ProcessingStatus.CANCELLED,
                ProcessingStatus.FAILED,
            },
            ProcessingStatus.RUNNING: {
                ProcessingStatus.READY,
                ProcessingStatus.NEEDS_REVIEW,
                ProcessingStatus.FAILED,
                ProcessingStatus.CANCELLED,
            },
            ProcessingStatus.FAILED: {ProcessingStatus.QUEUED},
            ProcessingStatus.NEEDS_REVIEW: {ProcessingStatus.READY, ProcessingStatus.QUEUED},
        }
        if target not in allowed.get(version.processing_status, set()):
            raise InvalidTransitionError(
                f"document version cannot transition from {version.processing_status} to {target}"
            )
        version.processing_status = target
        self.session.flush()
        return version


class IngestionRepository(TenantRepository[IngestionJob]):
    model = IngestionJob

    def add_job(self, job: IngestionJob) -> IngestionJob:
        return self.add(job)

    def transition(self, job: IngestionJob, target: ProcessingStatus) -> IngestionJob:
        allowed = {
            ProcessingStatus.QUEUED: {ProcessingStatus.RUNNING, ProcessingStatus.CANCELLED},
            ProcessingStatus.RUNNING: {
                ProcessingStatus.READY,
                ProcessingStatus.NEEDS_REVIEW,
                ProcessingStatus.FAILED,
                ProcessingStatus.CANCELLED,
            },
            ProcessingStatus.FAILED: {ProcessingStatus.QUEUED},
            ProcessingStatus.NEEDS_REVIEW: {ProcessingStatus.READY, ProcessingStatus.QUEUED},
        }
        if target not in allowed.get(job.status, set()):
            raise InvalidTransitionError(f"job cannot transition from {job.status} to {target}")
        now = datetime.now(UTC)
        if target is ProcessingStatus.RUNNING:
            job.started_at = now
            job.attempt_count += 1
        if target in {
            ProcessingStatus.READY,
            ProcessingStatus.FAILED,
            ProcessingStatus.CANCELLED,
        }:
            job.completed_at = now
        job.status = target
        self.session.flush()
        return job


class RequirementRepository(TenantRepository[Requirement]):
    model = Requirement

    def add_requirement(self, requirement: Requirement) -> Requirement:
        return self.add(requirement)

    def add_evidence(self, evidence: RequirementEvidence) -> RequirementEvidence:
        self.session.add(evidence)
        self.session.flush()
        return evidence

    def append_review(self, event: ReviewEvent) -> ReviewEvent:
        self.session.add(event)
        self.session.flush()
        return event


class RetrievalRepository(TenantRepository[RetrievalRun]):
    model = RetrievalRun

    def add_run(self, run: RetrievalRun) -> RetrievalRun:
        return self.add(run)

    def transition(self, run: RetrievalRun, target: RunStatus) -> RetrievalRun:
        allowed = {
            RunStatus.QUEUED: {RunStatus.RUNNING, RunStatus.CANCELLED},
            RunStatus.RUNNING: {
                RunStatus.COMPLETED,
                RunStatus.FAILED,
                RunStatus.CANCELLED,
            },
        }
        if target not in allowed.get(run.status, set()):
            raise InvalidTransitionError(f"run cannot transition from {run.status} to {target}")
        run.status = target
        self.session.flush()
        return run

    def add_hit(self, hit: RetrievalHit) -> RetrievalHit:
        self.session.add(hit)
        self.session.flush()
        return hit

    def add_answer(self, answer: Answer) -> Answer:
        self.session.add(answer)
        self.session.flush()
        return answer

    def add_citation(self, citation: Citation) -> Citation:
        self.session.add(citation)
        self.session.flush()
        return citation


class EvaluationDatasetRepository(TenantRepository[EvaluationDataset]):
    model = EvaluationDataset

    def add_dataset(self, dataset: EvaluationDataset) -> EvaluationDataset:
        return self.add(dataset)

    def add_case(self, case: EvaluationCase) -> EvaluationCase:
        self.session.add(case)
        self.session.flush()
        return case


class EvaluationRunRepository(TenantRepository[EvaluationRun]):
    model = EvaluationRun

    def add_run(self, run: EvaluationRun) -> EvaluationRun:
        return self.add(run)

    def transition(self, run: EvaluationRun, target: RunStatus) -> EvaluationRun:
        allowed = {
            RunStatus.QUEUED: {RunStatus.RUNNING, RunStatus.CANCELLED},
            RunStatus.RUNNING: {
                RunStatus.COMPLETED,
                RunStatus.FAILED,
                RunStatus.CANCELLED,
            },
        }
        if target not in allowed.get(run.status, set()):
            raise InvalidTransitionError(
                f"evaluation run cannot transition from {run.status} to {target}"
            )
        now = datetime.now(UTC)
        if target is RunStatus.RUNNING:
            run.started_at = now
        if target in {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}:
            run.completed_at = now
        run.status = target
        self.session.flush()
        return run

    def add_result(self, result: EvaluationResult) -> EvaluationResult:
        self.session.add(result)
        self.session.flush()
        return result
