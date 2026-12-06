"""Deterministic requirement normalization, evidence, and review rules."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evidenceos.domain.enums import RequirementModality, ReviewAction, ReviewState


class Reconciliation(StrEnum):
    SUPPORTED = "supported"
    ALTERNATIVE_SCOPES = "alternative_scopes"
    CONFLICT = "conflict"
    INCOMPLETE = "incomplete"
    NOT_SPECIFIED = "not_specified"
    NEEDS_REVIEW = "needs_review"


class EvidenceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    organization_id: UUID
    project_id: UUID
    document_version_id: UUID
    page_id: UUID | None = None
    block_id: UUID | None = None
    structural_path: str | None = None
    quote: str = Field(min_length=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)

    @model_validator(mode="after")
    def check_span(self) -> EvidenceSpan:
        if (self.page_id is None) == (self.block_id is None):
            raise ValueError("exactly one page or extraction block is required")
        if self.block_id is not None and not self.structural_path:
            raise ValueError("DOCX evidence requires a structural path")
        if self.char_end - self.char_start != len(self.quote):
            raise ValueError("quote length must match the exact evidence span")
        return self


class RequirementProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    canonical_name: str = Field(min_length=1, max_length=500)
    raw_text: str = Field(min_length=1)
    subject: str | None = None
    raw_value: str | None = None
    raw_unit: str | None = None
    modality: RequirementModality
    scope: str | None = None
    evidence: EvidenceSpan

    @model_validator(mode="after")
    def check_source_values(self) -> RequirementProposal:
        for value in (self.raw_text, self.raw_value, self.raw_unit):
            if value is not None and value not in self.evidence.quote:
                raise ValueError("raw requirement values must occur in cited evidence")
        return self


@dataclass(frozen=True)
class NormalizedQuantity:
    raw_value: str
    raw_unit: str
    canonical_value: Decimal
    canonical_unit: str


UNIT_FACTORS: dict[str, tuple[str, Decimal]] = {
    "pa": ("Pa", Decimal(1)),
    "kpa": ("Pa", Decimal(1000)),
    "mpa": ("Pa", Decimal(1000000)),
    "bar": ("Pa", Decimal(100000)),
    "mm": ("m", Decimal("0.001")),
    "cm": ("m", Decimal("0.01")),
    "m": ("m", Decimal(1)),
    "ms": ("s", Decimal("0.001")),
    "s": ("s", Decimal(1)),
    "min": ("s", Decimal(60)),
}


def normalize_quantity(raw_value: str, raw_unit: str) -> NormalizedQuantity:
    try:
        value = Decimal(raw_value)
    except InvalidOperation as exc:
        raise ValueError("value is not an explicit decimal quantity") from exc
    if not value.is_finite():
        raise ValueError("quantity must be finite")
    conversion = UNIT_FACTORS.get(raw_unit.strip().lower())
    if conversion is None:
        raise ValueError("unit is not in the controlled conversion dictionary")
    canonical_unit, factor = conversion
    return NormalizedQuantity(raw_value, raw_unit, value * factor, canonical_unit)


def canonical_term(raw: str, aliases: dict[str, str]) -> tuple[str, bool]:
    """Only an explicit project dictionary can map source terminology."""
    mapped = aliases.get(raw.casefold())
    return (mapped, True) if mapped is not None else (raw, False)


def verify_evidence(
    proposal: RequirementProposal,
    *,
    organization_id: UUID,
    project_id: UUID,
    document_version_id: UUID,
    page_text: str,
) -> None:
    span = proposal.evidence
    if (span.organization_id, span.project_id, span.document_version_id) != (
        organization_id,
        project_id,
        document_version_id,
    ):
        raise ValueError("evidence is outside the authorized document version")
    if page_text[span.char_start : span.char_end] != span.quote:
        raise ValueError("evidence does not resolve to the exact source span")


@dataclass(frozen=True)
class EffectiveReview:
    state: ReviewState
    canonical_name: str
    value: str | None
    unit: str | None
    last_event_id: UUID | None = None


@dataclass(frozen=True)
class ReviewDecision:
    event_id: UUID
    action: ReviewAction
    expected_previous_event_id: UUID | None
    reason: str | None = None
    canonical_name: str | None = None
    value: str | None = None
    unit: str | None = None


def apply_review(current: EffectiveReview, decision: ReviewDecision) -> EffectiveReview:
    """Reduce ordered immutable events; reject stale review attempts."""
    if decision.expected_previous_event_id != current.last_event_id:
        raise ValueError("concurrent review conflict")
    if decision.action == ReviewAction.EDIT:
        if not decision.reason or not decision.canonical_name:
            raise ValueError("edit requires a reason and canonical name")
        return EffectiveReview(
            ReviewState.EDITED,
            decision.canonical_name,
            decision.value,
            decision.unit,
            decision.event_id,
        )
    if decision.action == ReviewAction.REJECT:
        if not decision.reason:
            raise ValueError("rejection requires a reason")
        return replace(current, state=ReviewState.REJECTED, last_event_id=decision.event_id)
    if decision.action == ReviewAction.APPROVE:
        if current.state == ReviewState.REJECTED:
            raise ValueError("rejected requirement must be edited before approval")
        return replace(current, state=ReviewState.APPROVED, last_event_id=decision.event_id)
    raise ValueError("unsupported review action")


def reconcile(
    left: RequirementProposal,
    right: RequirementProposal,
    left_quantity: NormalizedQuantity | None,
    right_quantity: NormalizedQuantity | None,
) -> Reconciliation:
    if left.evidence.project_id != right.evidence.project_id:
        raise ValueError("cannot reconcile requirements across projects")
    if left.canonical_name != right.canonical_name or left.subject != right.subject:
        return Reconciliation.NEEDS_REVIEW
    if left.scope != right.scope:
        return Reconciliation.ALTERNATIVE_SCOPES
    if left_quantity is None or right_quantity is None:
        return Reconciliation.INCOMPLETE
    if left_quantity.canonical_unit != right_quantity.canonical_unit:
        return Reconciliation.NEEDS_REVIEW
    if (
        left_quantity.canonical_value != right_quantity.canonical_value
        or left.modality != right.modality
    ):
        return Reconciliation.CONFLICT
    return Reconciliation.SUPPORTED
