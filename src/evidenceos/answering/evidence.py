from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass

from evidenceos.answering.schemas import (
    EvidenceBudgets,
    EvidenceItem,
    EvidencePackage,
    ExcludedEvidence,
)
from evidenceos.retrieval.service import SearchHit, SearchResult


def conservative_tokens(value: str) -> int:
    """Documented conservative approximation: one token per three Unicode characters."""
    return max(1, math.ceil(len(value) / 3))


@dataclass(frozen=True)
class SubqueryResult:
    subquery_id: str
    result: SearchResult


def build_evidence_package(
    results: tuple[SubqueryResult, ...], budgets: EvidenceBudgets
) -> EvidencePackage:
    considered = sum(len(item.result.hits) for item in results)
    candidates: list[tuple[int, int, str, SearchHit]] = []
    for subquery_index, result_group in enumerate(results):
        for hit in result_group.result.hits:
            candidates.append((hit.rank, subquery_index, result_group.subquery_id, hit))
    candidates.sort(key=lambda row: (row[0], row[1], str(row[3].chunk_id)))
    selected: list[EvidenceItem] = []
    excluded: list[ExcludedEvidence] = []
    selected_chunks: dict[object, int] = {}
    per_query: dict[str, int] = {item.subquery_id: 0 for item in results}
    total_tokens = 0
    truncated_count = 0
    for _, _, subquery_id, raw_hit in candidates:
        hit = raw_hit
        if hit.chunk_id in selected_chunks:
            existing = selected[selected_chunks[hit.chunk_id]]
            if subquery_id not in existing.subquery_ids:
                selected[selected_chunks[hit.chunk_id]] = existing.model_copy(
                    update={"subquery_ids": (*existing.subquery_ids, subquery_id)}
                )
            excluded.append(ExcludedEvidence(chunk_ref=safe_ref(hit.chunk_id), reason="duplicate"))
            continue
        if per_query[subquery_id] >= budgets.per_subquery:
            excluded.append(
                ExcludedEvidence(chunk_ref=safe_ref(hit.chunk_id), reason="per_subquery_budget")
            )
            continue
        if len(selected) >= budgets.item_count:
            excluded.append(
                ExcludedEvidence(chunk_ref=safe_ref(hit.chunk_id), reason="item_budget")
            )
            continue
        text, was_truncated = _bounded_exact_prefix(hit.evidence_text, budgets.item_tokens)
        tokens = conservative_tokens(text)
        if total_tokens + tokens > budgets.total_evidence_tokens:
            excluded.append(
                ExcludedEvidence(chunk_ref=safe_ref(hit.chunk_id), reason="total_budget")
            )
            continue
        if not text:
            excluded.append(
                ExcludedEvidence(chunk_ref=safe_ref(hit.chunk_id), reason="item_budget")
            )
            continue
        evidence_item = EvidenceItem(
            evidence_id=f"E{len(selected) + 1}",
            evidence_text=text,
            context_prefix=_bounded_context(hit.context_prefix),
            document_role=hit.document_role,
            version_ref=safe_ref(hit.document_version_id),
            page_number=hit.page_number,
            structural_path=hit.structural_path,
            section_path=hit.section_path,
            extraction_method=hit.extraction_method,
            quality_state=hit.quality_state,
            retrieval_rank=hit.rank,
            subquery_ids=(subquery_id,),
            token_count=tokens,
            truncated=was_truncated,
        )
        selected_chunks[hit.chunk_id] = len(selected)
        selected.append(evidence_item)
        per_query[subquery_id] += 1
        total_tokens += tokens
        truncated_count += int(was_truncated)
    return EvidencePackage(
        items=tuple(selected),
        considered_count=considered,
        selected_count=len(selected),
        token_count=total_tokens,
        truncated_count=truncated_count,
        deduplicated_count=sum(item.reason == "duplicate" for item in excluded),
        subquery_coverage={key: value > 0 for key, value in per_query.items()},
        excluded=tuple(excluded),
    )


def serialize_untrusted_evidence(package: EvidencePackage) -> str:
    payload = {"untrusted_evidence": [item.model_dump(mode="json") for item in package.items]}
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _bounded_exact_prefix(value: str, max_tokens: int) -> tuple[str, bool]:
    if conservative_tokens(value) <= max_tokens:
        return value, False
    limit = max_tokens * 3
    return value[:limit], True


def _bounded_context(value: str | None) -> str | None:
    if value is None:
        return None
    return value[-600:]


def safe_ref(value: object) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]
