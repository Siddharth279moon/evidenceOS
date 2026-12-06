from uuid import uuid4

import pytest

from evidenceos.domain.enums import RequirementModality, ReviewAction, ReviewState
from evidenceos.requirements.extractor import extract_candidates
from evidenceos.requirements.logic import (
    EffectiveReview,
    EvidenceSpan,
    Reconciliation,
    RequirementProposal,
    ReviewDecision,
    apply_review,
    canonical_term,
    normalize_quantity,
    reconcile,
    verify_evidence,
)
from evidenceos.requirements.service import csv_safe


def proposal(*, project_id=None, scope="pump", value="10", unit="bar"):
    quote = f"Pump pressure must be {value} {unit}."
    span = EvidenceSpan(
        organization_id=uuid4(),
        project_id=project_id or uuid4(),
        document_version_id=uuid4(),
        page_id=uuid4(),
        quote=quote,
        char_start=5,
        char_end=5 + len(quote),
    )
    return RequirementProposal(
        canonical_name="pressure",
        raw_text=quote,
        subject="pump",
        raw_value=value,
        raw_unit=unit,
        modality=RequirementModality.MUST,
        scope=scope,
        evidence=span,
    )


def test_exact_evidence_and_explicit_quantities() -> None:
    item = proposal()
    verify_evidence(
        item,
        organization_id=item.evidence.organization_id,
        project_id=item.evidence.project_id,
        document_version_id=item.evidence.document_version_id,
        page_text="abcde" + item.evidence.quote,
    )
    with pytest.raises(ValueError, match="exact source span"):
        verify_evidence(
            item,
            organization_id=item.evidence.organization_id,
            project_id=item.evidence.project_id,
            document_version_id=item.evidence.document_version_id,
            page_text="abcde" + item.evidence.quote.lower(),
        )
    assert (
        normalize_quantity("10", "bar").canonical_value
        == normalize_quantity("1000", "kPa").canonical_value
    )
    with pytest.raises(ValueError, match="controlled conversion"):
        normalize_quantity("10", "unknown")
    assert canonical_term("PUMP", {"pump": "hydraulic pump"}) == ("hydraulic pump", True)
    assert canonical_term("unknown", {}) == ("unknown", False)


def test_review_edit_then_approve_preserves_edit_and_rejects_stale_event() -> None:
    original = EffectiveReview(ReviewState.UNREVIEWED, "pressure", "10", "bar")
    edit_id = uuid4()
    edited = apply_review(
        original,
        ReviewDecision(
            edit_id, ReviewAction.EDIT, None, "source correction", "pressure", "12", "bar"
        ),
    )
    approved = apply_review(
        edited,
        ReviewDecision(uuid4(), ReviewAction.APPROVE, edit_id),
    )
    assert (approved.state, approved.value, approved.unit) == (ReviewState.APPROVED, "12", "bar")
    with pytest.raises(ValueError, match="concurrent review"):
        apply_review(approved, ReviewDecision(uuid4(), ReviewAction.REJECT, None, "stale"))


def test_reconciliation_respects_project_and_component_scope() -> None:
    project = uuid4()
    first = proposal(project_id=project)
    second = proposal(project_id=project, value="1000", unit="kPa")
    assert (
        reconcile(first, second, normalize_quantity("10", "bar"), normalize_quantity("1000", "kPa"))
        == Reconciliation.SUPPORTED
    )
    different_scope = proposal(project_id=project, scope="valve")
    assert (
        reconcile(
            first, different_scope, normalize_quantity("10", "bar"), normalize_quantity("10", "bar")
        )
        == Reconciliation.ALTERNATIVE_SCOPES
    )
    with pytest.raises(ValueError, match="across projects"):
        reconcile(first, proposal(), None, None)


def test_extractor_is_bounded_and_preserves_exact_text() -> None:
    text = "Preface. Pump pressure must be 10 bar. Valve shall be 4 bar and 5 bar."
    candidates = extract_candidates(text)
    assert len(candidates) == 2
    assert text[candidates[0].start : candidates[0].end] == candidates[0].text
    assert (candidates[0].value, candidates[0].unit) == ("10", "bar")
    assert candidates[1].ambiguous and candidates[1].value is None
    assert len(extract_candidates(text, limit=1)) == 1


@pytest.mark.parametrize("value", ["=1+1", "+SUM(A1)", "-CMD", "@NOW()", "  =HYPERLINK()"])
def test_csv_formula_cells_are_forced_to_text(value: str) -> None:
    assert csv_safe(value) == "'" + value
    assert csv_safe("ordinary text") == "ordinary text"
