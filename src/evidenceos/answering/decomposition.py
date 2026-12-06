from __future__ import annotations

import re

from evidenceos.answering.schemas import QueryPlan, SubqueryPlan
from evidenceos.domain.enums import QueryIntent
from evidenceos.retrieval.filters import RetrievalFilters

DECOMPOSITION_VERSION = "p08-decomposition-v1"
_DECOMPOSED = {
    QueryIntent.COMPARISON,
    QueryIntent.SYNTHESIS,
    QueryIntent.CONFLICT,
    QueryIntent.REVISION,
}


def decompose_query(
    question: str,
    intent: QueryIntent,
    filters: RetrievalFilters,
    *,
    maximum_evidence_items: int = 5,
) -> QueryPlan:
    value = " ".join(question.split())
    if intent not in _DECOMPOSED:
        queries = [(value, "answer the question", "primary")]
    elif intent == QueryIntent.COMPARISON:
        sides = _comparison_sides(value)
        queries = [
            (f"{side}: {value}", f"retrieve comparison side {index}", f"side_{index}")
            for index, side in enumerate(sides, 1)
        ]
    elif intent == QueryIntent.CONFLICT:
        queries = [
            (value, "retrieve the first stated position", "position_1"),
            (
                value + " alternative contradictory position",
                "retrieve a second position",
                "position_2",
            ),
        ]
    elif intent == QueryIntent.REVISION:
        queries = [
            (value + " earlier version", "retrieve earlier-version evidence", "earlier"),
            (value + " later version", "retrieve later-version evidence", "later"),
        ]
    else:
        clauses = [part.strip(" ,;.") for part in re.split(r"\band\b|[;?]", value, flags=re.I)]
        usable = [part for part in clauses if part]
        queries = [
            (part, f"cover synthesis component {index}", "component")
            for index, part in enumerate(usable[:4], 1)
        ] or [(value, "cover synthesis question", "component")]
    deduplicated: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for query, purpose, role in queries:
        bounded = query[:1000].strip()
        key = bounded.casefold()
        if bounded and key not in seen:
            seen.add(key)
            deduplicated.append((bounded, purpose, role))
    return QueryPlan(
        parent_question=value,
        intent=intent,
        subqueries=tuple(
            SubqueryPlan(
                subquery_id=f"Q{index}",
                query=query,
                purpose=purpose,
                expected_evidence_role=role,
                inherited_filters=filters,
                maximum_evidence_items=maximum_evidence_items,
            )
            for index, (query, purpose, role) in enumerate(deduplicated[:4], 1)
        ),
    )


def _comparison_sides(question: str) -> tuple[str, str]:
    match = re.search(
        r"(?:compare\s+)?(.+?)\s+(?:and|versus|vs\.?)\s+(.+?)(?:[?.]|$)", question, re.I
    )
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return "first requested side", "second requested side"
