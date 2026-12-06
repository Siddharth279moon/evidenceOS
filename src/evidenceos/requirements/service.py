"""Tenant-scoped persistence and review of evidence-linked requirements."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.domain.enums import (
    ConfidenceState,
    ExtractionMethod,
    RequirementModality,
    ReviewAction,
    ReviewState,
    ValidationState,
)
from evidenceos.persistence.intake_repositories import IntakeRepository
from evidenceos.persistence.models import (
    Document,
    DocumentVersion,
    ExtractionBlock,
    ExtractionRun,
    Page,
    Project,
    Requirement,
    RequirementEvidence,
    ReviewEvent,
)
from evidenceos.requirements.extractor import Candidate, extract_candidates
from evidenceos.requirements.logic import (
    EffectiveReview,
    EvidenceSpan,
    RequirementProposal,
    ReviewDecision,
    apply_review,
    canonical_term,
    normalize_quantity,
    verify_evidence,
)
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import PermissionDenied, ResourceNotFound
from evidenceos.security.policy import Permission, is_allowed


class RequirementSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_version_id: UUID
    page_id: UUID | None = None
    extraction_block_id: UUID | None = None
    requirement_key: str = Field(min_length=1, max_length=200)
    canonical_name: str = Field(min_length=1, max_length=500)
    raw_text: str = Field(min_length=1)
    subject: str | None = None
    raw_value: str | None = None
    raw_unit: str | None = None
    modality: RequirementModality
    scope: str | None = None
    quote: str = Field(min_length=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)

    @model_validator(mode="after")
    def one_location(self) -> RequirementSubmission:
        if (self.page_id is None) == (self.extraction_block_id is None):
            raise ValueError("exactly one page or extraction block is required")
        return self


class ReviewSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: ReviewAction
    expected_previous_event_id: UUID | None = None
    reason: str | None = Field(default=None, max_length=2000)
    canonical_name: str | None = Field(default=None, max_length=500)
    value: str | None = Field(default=None, max_length=200)
    unit: str | None = Field(default=None, max_length=100)


@dataclass(frozen=True)
class RequirementView:
    id: UUID
    project_id: UUID
    document_version_id: UUID
    requirement_key: str
    canonical_name: str
    raw_text: str
    raw_value: str | None
    raw_unit: str | None
    normalized_value: str | None
    normalized_unit: str | None
    effective_value: str | None
    effective_unit: str | None
    effective_name: str
    modality: str
    scope: str | None
    review_state: str
    reconciliation_state: str
    validation_state: str
    source_current: bool
    evidence_quote: str
    page_id: UUID | None
    extraction_block_id: UUID | None
    structural_path: str | None
    char_start: int
    char_end: int
    last_event_id: UUID | None
    page_number: int | None = None


@dataclass(frozen=True)
class ReviewEventView:
    id: UUID
    actor_user_id: UUID
    action: str
    reason: str | None
    before_state: dict[str, object] | None
    after_state: dict[str, object]
    created_at: datetime


class ReviewConflict(ValueError):
    pass


def csv_safe(value: object) -> object:
    """Force potentially executable spreadsheet cells to text."""
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
        return "'" + value
    return value


class RequirementService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self.factory = factory

    def set_aliases(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        aliases: dict[str, str],
    ) -> dict[str, str]:
        if len(aliases) > 100 or any(
            not source.strip() or not target.strip() or len(source) > 200 or len(target) > 500
            for source, target in aliases.items()
        ):
            raise ValueError("alias dictionary exceeds bounds or contains empty terms")
        normalized = {
            source.casefold().strip(): target.strip() for source, target in aliases.items()
        }
        if len(normalized) != len(aliases):
            raise ValueError("alias dictionary contains duplicate normalized terms")
        with self.factory.begin() as session:
            self._authorize(session, principal, project_id, Permission.EDIT_PROJECT_CONTENT)
            project = session.get(Project, project_id, with_for_update=True)
            assert project is not None
            if session.scalar(
                select(Requirement.id).where(Requirement.project_id == project_id).limit(1)
            ):
                raise ReviewConflict("aliases are frozen after requirement extraction")
            project.requirement_aliases_json = normalized
            return normalized

    @staticmethod
    def _authorize(
        session: Session,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        permission: Permission,
    ) -> UUID:
        context = IntakeRepository(session).project_context(project_id, principal.user_id)
        if context is None:
            raise ResourceNotFound
        project, organization_role, project_role = context
        if not is_allowed(
            permission, organization_role=organization_role, project_role=project_role
        ):
            raise PermissionDenied
        return project.organization_id

    def create(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        body: RequirementSubmission,
        *,
        extraction_method: ExtractionMethod = ExtractionMethod.HUMAN,
        confidence: ConfidenceState = ConfidenceState.HIGH,
        validation_state: ValidationState = ValidationState.VALID,
    ) -> RequirementView:
        with self.factory.begin() as session:
            organization_id = self._authorize(
                session, principal, project_id, Permission.EDIT_PROJECT_CONTENT
            )
            version = session.get(DocumentVersion, body.document_version_id)
            page = session.get(Page, body.page_id) if body.page_id else None
            block = (
                session.get(ExtractionBlock, body.extraction_block_id)
                if body.extraction_block_id
                else None
            )
            source = page or block
            if (
                version is None
                or source is None
                or version.project_id != project_id
                or version.organization_id != organization_id
                or source.document_version_id != version.id
                or source.project_id != project_id
                or source.organization_id != organization_id
                or (block is not None and block.structural_path is None)
            ):
                raise ResourceNotFound
            document = session.get(Document, version.document_id)
            if document is None or document.project_id != project_id:
                raise ResourceNotFound
            proposal = RequirementProposal(
                canonical_name=body.canonical_name,
                raw_text=body.raw_text,
                subject=body.subject,
                raw_value=body.raw_value,
                raw_unit=body.raw_unit,
                modality=body.modality,
                scope=body.scope,
                evidence=EvidenceSpan(
                    organization_id=organization_id,
                    project_id=project_id,
                    document_version_id=version.id,
                    page_id=page.id if page else None,
                    block_id=block.id if block else None,
                    structural_path=block.structural_path if block else None,
                    quote=body.quote,
                    char_start=body.char_start,
                    char_end=body.char_end,
                ),
            )
            verify_evidence(
                proposal,
                organization_id=organization_id,
                project_id=project_id,
                document_version_id=version.id,
                page_text=source.text,
            )
            existing = session.scalar(
                select(Requirement).where(
                    Requirement.document_version_id == version.id,
                    Requirement.requirement_key == body.requirement_key,
                )
            )
            if existing is not None:
                existing_evidence = session.scalar(
                    select(RequirementEvidence).where(
                        RequirementEvidence.requirement_id == existing.id
                    )
                )
                if (
                    (existing.raw_text, existing.canonical_name)
                    != (body.raw_text, body.canonical_name)
                    or existing_evidence is None
                    or (
                        existing_evidence.quote,
                        existing_evidence.char_start,
                        existing_evidence.char_end,
                        existing_evidence.page_id,
                        existing_evidence.extraction_block_id,
                    )
                    != (
                        body.quote,
                        body.char_start,
                        body.char_end,
                        body.page_id,
                        body.extraction_block_id,
                    )
                ):
                    raise ReviewConflict("requirement key already identifies different evidence")
                return self._view(session, existing)
            quantity = None
            quantity_needs_review = False
            if body.raw_value is not None and body.raw_unit is not None:
                try:
                    quantity = normalize_quantity(body.raw_value, body.raw_unit)
                except ValueError:
                    quantity_needs_review = True
            requirement = Requirement(
                organization_id=organization_id,
                project_id=project_id,
                document_version_id=version.id,
                requirement_key=body.requirement_key,
                canonical_name=body.canonical_name,
                raw_text=body.raw_text,
                statement=body.raw_text,
                subject=body.subject,
                modality=body.modality,
                normalized_value={
                    "raw_value": body.raw_value,
                    "raw_unit": body.raw_unit,
                    "canonical_value": str(quantity.canonical_value) if quantity else None,
                    "canonical_unit": quantity.canonical_unit if quantity else None,
                    "explicit": body.raw_value is not None,
                },
                unit=body.raw_unit,
                scope=body.scope,
                document_role=document.role,
                extraction_method=extraction_method,
                confidence=confidence,
                validation_state=(
                    ValidationState.NEEDS_REVIEW if quantity_needs_review else validation_state
                ),
                review_state=ReviewState.UNREVIEWED,
            )
            session.add(requirement)
            session.flush()
            evidence = RequirementEvidence(
                organization_id=organization_id,
                project_id=project_id,
                requirement_id=requirement.id,
                document_version_id=version.id,
                page_id=page.id if page else None,
                extraction_block_id=block.id if block else None,
                structural_path=block.structural_path if block else None,
                quote=body.quote,
                char_start=body.char_start,
                char_end=body.char_end,
            )
            session.add(evidence)
            session.flush()
            return self._view(session, requirement)

    def extract(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        document_version_id: UUID,
    ) -> list[RequirementView]:
        """Idempotently extract at most 100 explicit statements from the active P05 run."""
        with self.factory() as session:
            organization_id = self._authorize(
                session, principal, project_id, Permission.EDIT_PROJECT_CONTENT
            )
            version = session.get(DocumentVersion, document_version_id)
            if (
                version is None
                or version.project_id != project_id
                or version.organization_id != organization_id
            ):
                raise ResourceNotFound
            run = session.scalar(
                select(ExtractionRun).where(
                    ExtractionRun.document_version_id == version.id, ExtractionRun.active.is_(True)
                )
            )
            if run is None:
                return []
            project = session.get(Project, project_id)
            assert project is not None
            aliases = project.requirement_aliases_json
            if "pdf" in version.media_type:
                sources: list[Page | ExtractionBlock] = list(
                    session.scalars(
                        select(Page)
                        .where(Page.extraction_run_id == run.id)
                        .order_by(Page.page_number)
                    )
                )
            else:
                sources = list(
                    session.scalars(
                        select(ExtractionBlock)
                        .where(
                            ExtractionBlock.extraction_run_id == run.id,
                            ExtractionBlock.structural_path.is_not(None),
                        )
                        .order_by(ExtractionBlock.block_order)
                    )
                )
            candidates: list[tuple[Page | ExtractionBlock, Candidate]] = []
            for source in sources:
                for candidate in extract_candidates(source.text, limit=100 - len(candidates)):
                    candidates.append((source, candidate))
                if len(candidates) >= 100:
                    break
        results = []
        for source, candidate in candidates:
            locator = f"{run.id}:{source.id}:{candidate.start}:{candidate.end}"
            key = "AUTO-" + hashlib.sha256(locator.encode()).hexdigest()[:32]
            is_page = isinstance(source, Page)
            results.append(
                self.create(
                    principal,
                    project_id,
                    RequirementSubmission(
                        document_version_id=document_version_id,
                        page_id=source.id if is_page else None,
                        extraction_block_id=None if is_page else source.id,
                        requirement_key=key,
                        canonical_name=canonical_term(candidate.subject, aliases)[0],
                        raw_text=candidate.text,
                        subject=canonical_term(candidate.subject, aliases)[0],
                        raw_value=candidate.value,
                        raw_unit=candidate.unit,
                        modality=RequirementModality.MUST,
                        scope=None,
                        quote=candidate.text,
                        char_start=candidate.start,
                        char_end=candidate.end,
                    ),
                    extraction_method=ExtractionMethod.RULE,
                    confidence=ConfidenceState.LOW
                    if candidate.ambiguous
                    else ConfidenceState.MEDIUM,
                    validation_state=(
                        ValidationState.NEEDS_REVIEW
                        if candidate.ambiguous
                        else ValidationState.VALID
                    ),
                )
            )
        return results

    def list(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> list[RequirementView]:
        with self.factory() as session:
            self._authorize(session, principal, project_id, Permission.READ_PROJECT_CONTENT)
            rows = session.scalars(
                select(Requirement)
                .where(Requirement.project_id == project_id)
                .order_by(Requirement.created_at, Requirement.id)
                .offset(offset)
                .limit(limit)
            ).all()
            return [self._view(session, row) for row in rows]

    def get(self, principal: AuthenticatedPrincipal, requirement_id: UUID) -> RequirementView:
        with self.factory() as session:
            requirement = session.get(Requirement, requirement_id)
            if requirement is None:
                raise ResourceNotFound
            self._authorize(
                session, principal, requirement.project_id, Permission.READ_PROJECT_CONTENT
            )
            return self._view(session, requirement)

    def history(
        self, principal: AuthenticatedPrincipal, requirement_id: UUID
    ) -> Sequence[ReviewEventView]:
        with self.factory() as session:
            requirement = session.get(Requirement, requirement_id)
            if requirement is None:
                raise ResourceNotFound
            self._authorize(
                session, principal, requirement.project_id, Permission.READ_PROJECT_CONTENT
            )
            events = session.scalars(
                select(ReviewEvent)
                .where(ReviewEvent.requirement_id == requirement_id)
                .order_by(ReviewEvent.created_at, ReviewEvent.id)
            ).all()
            return [
                ReviewEventView(
                    id=item.id,
                    actor_user_id=item.actor_user_id,
                    action=item.action.value,
                    reason=item.reason,
                    before_state=item.before_state,
                    after_state=item.after_state,
                    created_at=item.created_at,
                )
                for item in events
            ]

    def reconciliation(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        canonical_name: str,
    ) -> dict[str, object]:
        with self.factory() as session:
            self._authorize(session, principal, project_id, Permission.READ_PROJECT_CONTENT)
            rows = session.scalars(
                select(Requirement)
                .where(
                    Requirement.project_id == project_id,
                    Requirement.canonical_name == canonical_name,
                )
                .limit(101)
            ).all()
            if len(rows) > 100:
                raise ReviewConflict("reconciliation exceeds 100 source records")
            views = [self._view(session, row) for row in rows]
            states = {view.reconciliation_state for view in views}
            state = (
                "not_specified"
                if not views
                else "conflict"
                if "conflict" in states
                else "needs_review"
                if "needs_review" in states
                else "incomplete"
                if "incomplete" in states
                else "alternative_scopes"
                if "alternative_scopes" in states
                else "supported"
            )
            return {"state": state, "requirements": views}

    def review(
        self,
        principal: AuthenticatedPrincipal,
        requirement_id: UUID,
        body: ReviewSubmission,
    ) -> RequirementView:
        with self.factory.begin() as session:
            requirement = session.scalar(
                select(Requirement).where(Requirement.id == requirement_id).with_for_update()
            )
            if requirement is None:
                raise ResourceNotFound
            self._authorize(
                session, principal, requirement.project_id, Permission.REVIEW_REQUIREMENT
            )
            current = self._effective(session, requirement)
            try:
                decision = ReviewDecision(
                    uuid4(),
                    body.action,
                    body.expected_previous_event_id,
                    body.reason,
                    body.canonical_name,
                    body.value,
                    body.unit,
                )
                updated = apply_review(current, decision)
            except ValueError as exc:
                raise ReviewConflict(str(exc)) from exc
            event = ReviewEvent(
                id=decision.event_id,
                organization_id=requirement.organization_id,
                project_id=requirement.project_id,
                requirement_id=requirement.id,
                actor_user_id=principal.user_id,
                action=body.action,
                before_state=self._state(current),
                after_state=self._state(updated),
                reason=body.reason,
            )
            session.add(event)
            requirement.review_state = updated.state
            session.flush()
            return self._view(session, requirement)

    @staticmethod
    def _state(value: EffectiveReview) -> dict[str, str | None]:
        return {
            "review_state": value.state.value,
            "canonical_name": value.canonical_name,
            "value": value.value,
            "unit": value.unit,
            "last_event_id": str(value.last_event_id) if value.last_event_id else None,
        }

    def _effective(self, session: Session, requirement: Requirement) -> EffectiveReview:
        data = requirement.normalized_value or {}
        current = EffectiveReview(
            ReviewState.UNREVIEWED,
            requirement.canonical_name,
            data.get("raw_value"),
            data.get("raw_unit"),
        )
        events = session.scalars(
            select(ReviewEvent).where(ReviewEvent.requirement_id == requirement.id)
        ).all()
        remaining = {event.id: event for event in events}
        while remaining:
            previous = str(current.last_event_id) if current.last_event_id else None
            successors = [
                event
                for event in remaining.values()
                if event.before_state and event.before_state.get("last_event_id") == previous
            ]
            if len(successors) != 1:
                raise ValueError("review event chain is inconsistent")
            event = successors[0]
            after = event.after_state
            current = apply_review(
                current,
                ReviewDecision(
                    event.id,
                    event.action,
                    current.last_event_id,
                    event.reason,
                    after.get("canonical_name"),
                    after.get("value"),
                    after.get("unit"),
                ),
            )
            if self._state(current) != after:
                raise ValueError("review event state does not match its history")
            del remaining[event.id]
        return current

    def _view(self, session: Session, requirement: Requirement) -> RequirementView:
        evidence = session.scalar(
            select(RequirementEvidence)
            .where(RequirementEvidence.requirement_id == requirement.id)
            .order_by(RequirementEvidence.created_at, RequirementEvidence.id)
        )
        if evidence is None:
            raise ValueError("requirement has no evidence")
        effective = self._effective(session, requirement)
        value = requirement.normalized_value or {}
        peers = session.scalars(
            select(Requirement).where(
                Requirement.organization_id == requirement.organization_id,
                Requirement.project_id == requirement.project_id,
                Requirement.canonical_name == requirement.canonical_name,
                Requirement.subject == requirement.subject,
                Requirement.id != requirement.id,
            )
        ).all()
        state = "supported" if value.get("canonical_value") is not None else "incomplete"
        for peer in peers:
            if peer.scope != requirement.scope:
                if state == "supported":
                    state = "alternative_scopes"
                continue
            other = peer.normalized_value or {}
            if value.get("canonical_value") is None or other.get("canonical_value") is None:
                state = "incomplete"
            elif value.get("canonical_unit") != other.get("canonical_unit"):
                state = "needs_review"
            elif (
                value.get("canonical_value") != other.get("canonical_value")
                or requirement.modality != peer.modality
            ):
                state = "conflict"
                break
        source = (
            session.get(Page, evidence.page_id)
            if evidence.page_id
            else session.get(ExtractionBlock, evidence.extraction_block_id)
        )
        run = (
            session.get(ExtractionRun, source.extraction_run_id)
            if source and source.extraction_run_id
            else None
        )
        version = session.get(DocumentVersion, requirement.document_version_id)
        latest_version_number = (
            session.scalar(
                select(func.max(DocumentVersion.version_number)).where(
                    DocumentVersion.document_id == version.document_id,
                    DocumentVersion.project_id == requirement.project_id,
                )
            )
            if version
            else None
        )
        return RequirementView(
            requirement.id,
            requirement.project_id,
            requirement.document_version_id,
            requirement.requirement_key,
            requirement.canonical_name,
            requirement.raw_text,
            value.get("raw_value"),
            value.get("raw_unit"),
            value.get("canonical_value"),
            value.get("canonical_unit"),
            effective.value,
            effective.unit,
            effective.canonical_name,
            requirement.modality.value,
            requirement.scope,
            effective.state.value,
            state,
            requirement.validation_state.value,
            bool(
                run and run.active and version and version.version_number == latest_version_number
            ),
            evidence.quote,
            evidence.page_id,
            evidence.extraction_block_id,
            evidence.structural_path,
            evidence.char_start,
            evidence.char_end,
            effective.last_event_id,
            source.page_number if source else None,
        )

    def export(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        *,
        format: str,
    ) -> str:
        rows = self.list(principal, project_id, limit=10001)
        if len(rows) > 10000:
            raise ReviewConflict("project export exceeds the 10000 requirement limit")
        records = [
            {
                "requirement_id": str(row.id),
                "canonical_name": row.canonical_name,
                "raw_text": row.raw_text,
                "raw_value": row.raw_value,
                "raw_unit": row.raw_unit,
                "normalized_value": row.normalized_value,
                "normalized_unit": row.normalized_unit,
                "effective_value": row.effective_value,
                "effective_unit": row.effective_unit,
                "effective_name": row.effective_name,
                "review_state": row.review_state,
                "reconciliation_state": row.reconciliation_state,
                "validation_state": row.validation_state,
                "source_current": row.source_current,
                "export_status": (
                    "stale"
                    if not row.source_current
                    else "conflict"
                    if row.reconciliation_state == "conflict"
                    else "incomplete"
                    if row.reconciliation_state == "incomplete"
                    else "rejected"
                    if row.review_state == "rejected"
                    else "approved"
                    if row.review_state == "approved"
                    else "unreviewed"
                ),
                "document_version_id": str(row.document_version_id),
                "evidence_quote": row.evidence_quote,
            }
            for row in rows
        ]
        if format == "json":
            return json.dumps(records, ensure_ascii=False)
        if format == "csv":
            output = io.StringIO()
            fields = (
                list(records[0])
                if records
                else [
                    "requirement_id",
                    "canonical_name",
                    "raw_text",
                    "raw_value",
                    "raw_unit",
                    "normalized_value",
                    "normalized_unit",
                    "effective_value",
                    "effective_unit",
                    "effective_name",
                    "review_state",
                    "reconciliation_state",
                    "validation_state",
                    "source_current",
                    "export_status",
                    "document_version_id",
                    "evidence_quote",
                ]
            )
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            writer.writerows(
                {key: csv_safe(value) for key, value in record.items()} for record in records
            )
            return output.getvalue()
        raise ValueError("unsupported export format")
