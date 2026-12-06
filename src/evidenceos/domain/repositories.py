from __future__ import annotations

from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from evidenceos.domain.enums import ProcessingStatus, RunStatus

if TYPE_CHECKING:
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


class IdentityStore(Protocol):
    def add_user(self, user: User) -> User: ...

    def get_user(self, user_id: UUID) -> User | None: ...

    def add_organization_membership(
        self, membership: OrganizationMembership
    ) -> OrganizationMembership: ...


class ProjectStore(Protocol):
    def get_project(self, project_id: UUID, *, organization_id: UUID) -> Project | None: ...

    def add_project_membership(self, membership: ProjectMembership) -> ProjectMembership: ...


class DocumentStore(Protocol):
    def add_document(self, document: Document) -> Document: ...

    def add_version(self, version: DocumentVersion) -> DocumentVersion: ...

    def get_version(
        self, version_id: UUID, *, organization_id: UUID, project_id: UUID
    ) -> DocumentVersion | None: ...

    def transition_version(
        self, version: DocumentVersion, target: ProcessingStatus
    ) -> DocumentVersion: ...


class IngestionStore(Protocol):
    def add_job(self, job: IngestionJob) -> IngestionJob: ...

    def transition(self, job: IngestionJob, target: ProcessingStatus) -> IngestionJob: ...


class RequirementStore(Protocol):
    def add_requirement(self, requirement: Requirement) -> Requirement: ...

    def add_evidence(self, evidence: RequirementEvidence) -> RequirementEvidence: ...

    def append_review(self, event: ReviewEvent) -> ReviewEvent: ...


class RetrievalStore(Protocol):
    def add_run(self, run: RetrievalRun) -> RetrievalRun: ...

    def transition(self, run: RetrievalRun, target: RunStatus) -> RetrievalRun: ...

    def add_hit(self, hit: RetrievalHit) -> RetrievalHit: ...

    def add_answer(self, answer: Answer) -> Answer: ...

    def add_citation(self, citation: Citation) -> Citation: ...


class EvaluationStore(Protocol):
    def add_dataset(self, dataset: EvaluationDataset) -> EvaluationDataset: ...

    def add_case(self, case: EvaluationCase) -> EvaluationCase: ...

    def add_run(self, run: EvaluationRun) -> EvaluationRun: ...

    def transition(self, run: EvaluationRun, target: RunStatus) -> EvaluationRun: ...

    def add_result(self, result: EvaluationResult) -> EvaluationResult: ...
