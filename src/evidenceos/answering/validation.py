from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from evidenceos.answering.schemas import (
    AnswerProposal,
    EvidencePackage,
    ValidationResult,
    VerifiedCitation,
)
from evidenceos.domain.enums import AnswerState, QueryIntent

VALIDATOR_VERSION = "p08-validator-v1"
_NUMBER = re.compile(r"(?<!\w)[+-]?(?:\d+(?:[.,]\d+)?)(?!\w)")
_UNIT = re.compile(
    r"(?i)(?<!\w)(?:mm|cm|m|km|kg|g|mg|s|ms|h|hz|khz|mhz|v|kv|a|ma|w|kw|mw|%|°c)(?!\w)"
)
_DATE_VERSION = re.compile(r"(?i)\b(?:v(?:ersion)?\s*)?\d+(?:\.\d+){1,3}\b|\b\d{4}-\d{2}-\d{2}\b")
_PRESSURE_UNIT = re.compile(r"(?i)(?<!\w)(?:mpa|kpa|pa)(?!\w)")


@dataclass(frozen=True)
class EvidenceAuthority:
    evidence_id: str
    organization_id: UUID
    project_id: UUID
    document_version_id: UUID
    chunk_id: UUID
    retrieval_hit_id: UUID | None
    evidence_text: str
    context_prefix: str | None
    page_number: int | None
    structural_path: str | None
    section_path: tuple[str, ...]


def validate_answer(
    proposal: AnswerProposal,
    package: EvidencePackage,
    authority: dict[str, EvidenceAuthority],
    *,
    expected_intent: QueryIntent,
    organization_id: UUID,
    project_id: UUID,
) -> ValidationResult:
    failures: list[str] = []
    decisions: list[str] = []
    citations: list[VerifiedCitation] = []
    if proposal.intent != expected_intent:
        failures.append("INTENT_MISMATCH")
    if proposal.answer_state != AnswerState.SUCCESS:
        return ValidationResult(
            valid=not failures,
            failure_codes=tuple(failures),
            decisions=("non-success answer contains no factual claims",),
        )
    package_ids = {item.evidence_id for item in package.items}
    claim_ids: set[str] = set()
    ordinal = 1
    comparison_sides: set[str] = set()
    cited_versions: set[UUID] = set()
    for claim in proposal.claims:
        if claim.claim_id in claim_ids:
            failures.append("DUPLICATE_CLAIM_ID")
        claim_ids.add(claim.claim_id)
        if not claim.evidence:
            failures.append("UNCITED_CLAIM")
            continue
        cited_texts: list[str] = []
        if claim.comparison_side:
            comparison_sides.add(claim.comparison_side.casefold())
        for reference in claim.evidence:
            if reference.evidence_id not in package_ids or reference.evidence_id not in authority:
                failures.append("UNKNOWN_EVIDENCE_ID")
                continue
            source = authority[reference.evidence_id]
            if source.organization_id != organization_id or source.project_id != project_id:
                failures.append("UNAUTHORIZED_EVIDENCE")
                continue
            offsets = _resolve_exact(
                source.evidence_text, reference.exact_quote, reference.occurrence
            )
            if offsets is None:
                if source.context_prefix and reference.exact_quote in source.context_prefix:
                    failures.append("SYNTHETIC_CONTEXT_QUOTE")
                else:
                    failures.append("QUOTE_NOT_EXACT_OR_AMBIGUOUS")
                continue
            start, end = offsets
            cited_texts.append(reference.exact_quote)
            cited_versions.add(source.document_version_id)
            citations.append(
                VerifiedCitation(
                    ordinal=ordinal,
                    claim_id=claim.claim_id,
                    evidence_id=reference.evidence_id,
                    quote=reference.exact_quote,
                    char_start=start,
                    char_end=end,
                    document_version_id=source.document_version_id,
                    chunk_id=source.chunk_id,
                    retrieval_hit_id=source.retrieval_hit_id,
                    page_number=source.page_number,
                    structural_path=source.structural_path,
                    section_path=source.section_path,
                )
            )
            ordinal += 1
        joined = " ".join(cited_texts)
        if not cited_texts:
            failures.append("CLAIM_WITHOUT_VERIFIED_CITATION")
        for number in _NUMBER.findall(claim.text):
            if number not in joined:
                failures.append("UNSUPPORTED_NUMERIC_VALUE")
        for unit in (*_UNIT.findall(claim.text), *_PRESSURE_UNIT.findall(claim.text)):
            if unit.casefold() not in joined.casefold():
                failures.append("UNSUPPORTED_OR_CHANGED_UNIT")
        for version in _DATE_VERSION.findall(claim.text):
            if version.casefold() not in joined.casefold():
                failures.append("UNSUPPORTED_DATE_OR_VERSION")
    if expected_intent == QueryIntent.COMPARISON and len(comparison_sides) < 2:
        failures.append("MISSING_COMPARISON_SIDE")
    if expected_intent == QueryIntent.CONFLICT and len(proposal.claims) < 2:
        failures.append("MISSING_CONFLICT_POSITION")
    if expected_intent == QueryIntent.REVISION and len(cited_versions) < 2:
        failures.append("MISSING_REVISION_VERSION")
    decisions.extend(
        (
            "all citations resolved against server evidence map",
            "exact contiguous quote matching used without fuzzy repair",
            "deterministic numeric, unit, date, version, and intent checks applied",
        )
    )
    unique_failures = tuple(dict.fromkeys(failures))
    return ValidationResult(
        valid=not unique_failures,
        failure_codes=unique_failures,
        decisions=tuple(decisions),
        citations=tuple(citations) if not unique_failures else (),
    )


def _resolve_exact(text: str, quote: str, occurrence: int | None) -> tuple[int, int] | None:
    normalized_text = text.replace("\r\n", "\n")
    normalized_quote = quote.replace("\r\n", "\n")
    starts: list[int] = []
    cursor = 0
    while True:
        found = normalized_text.find(normalized_quote, cursor)
        if found < 0:
            break
        starts.append(found)
        cursor = found + 1
    if not starts:
        return None
    if occurrence is None:
        if len(starts) != 1:
            return None
        start = starts[0]
    elif occurrence > len(starts):
        return None
    else:
        start = starts[occurrence - 1]
    return start, start + len(normalized_quote)


def render_answer(proposal: AnswerProposal, citations: tuple[VerifiedCitation, ...]) -> str:
    if proposal.answer_state == AnswerState.REFUSAL:
        return proposal.refusal_reason or "The request cannot be answered from authorized evidence."
    if proposal.answer_state == AnswerState.CLARIFICATION:
        return proposal.clarification_question or "Please clarify the request."
    if proposal.answer_state == AnswerState.FAILURE:
        return "The answer could not be generated safely. Please retry later."
    by_claim: dict[str, list[int]] = {}
    for citation in citations:
        by_claim.setdefault(citation.claim_id, []).append(citation.ordinal)
    return "\n".join(
        f"{claim.text} " + "".join(f"[{ordinal}]" for ordinal in by_claim[claim.claim_id])
        for claim in proposal.claims
    )
