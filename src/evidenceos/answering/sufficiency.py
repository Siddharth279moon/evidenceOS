from __future__ import annotations

from dataclasses import dataclass

from evidenceos.answering.schemas import EvidencePackage
from evidenceos.domain.enums import QueryIntent

SUFFICIENCY_POLICY_VERSION = "p08-sufficiency-v1-frozen"


@dataclass(frozen=True)
class SufficiencyDecision:
    sufficient: bool
    reason_code: str | None
    decisions: tuple[str, ...]


def assess_sufficiency(intent: QueryIntent, package: EvidencePackage) -> SufficiencyDecision:
    if intent in {QueryIntent.UNANSWERABLE, QueryIntent.MISSING_INFORMATION}:
        return SufficiencyDecision(False, "INSUFFICIENT_EVIDENCE", ("intent requires refusal",))
    if not package.items:
        return SufficiencyDecision(False, "INSUFFICIENT_EVIDENCE", ("no selected evidence",))
    if any(not covered for covered in package.subquery_coverage.values()):
        code = (
            "MISSING_COMPARISON_SIDE"
            if intent == QueryIntent.COMPARISON
            else "INSUFFICIENT_EVIDENCE"
        )
        return SufficiencyDecision(False, code, ("required subquery coverage missing",))
    if all(item.quality_state in {"low", "unknown"} for item in package.items):
        return SufficiencyDecision(
            False, "INSUFFICIENT_EVIDENCE", ("all evidence has low quality",)
        )
    if intent == QueryIntent.COMPARISON and len(package.subquery_coverage) < 2:
        return SufficiencyDecision(
            False, "MISSING_COMPARISON_SIDE", ("comparison requires two sides",)
        )
    if intent == QueryIntent.CONFLICT:
        sources = {item.version_ref for item in package.items}
        if len(sources) < 2:
            return SufficiencyDecision(
                False, "CONFLICTING_EVIDENCE", ("two positions not established",)
            )
    if intent == QueryIntent.REVISION:
        sources = {item.version_ref for item in package.items}
        if len(sources) < 2:
            return SufficiencyDecision(
                False, "INSUFFICIENT_EVIDENCE", ("two versions not established",)
            )
    if intent == QueryIntent.LOCATION and any(
        (item.page_number is None) == (item.structural_path is None) for item in package.items
    ):
        return SufficiencyDecision(False, "INSUFFICIENT_EVIDENCE", ("location provenance missing",))
    return SufficiencyDecision(True, None, ("versioned intent policy satisfied",))
