from __future__ import annotations

import re
from typing import Protocol

from evidenceos.answering.schemas import IntentClassification
from evidenceos.domain.enums import QueryIntent

INTENT_POLICY_VERSION = "p08-intent-v1"


class IntentModel(Protocol):
    def classify(self, question: str) -> IntentClassification: ...


_RULES: tuple[tuple[QueryIntent, re.Pattern[str], str], ...] = (
    (
        QueryIntent.CONFLICT,
        re.compile(r"\b(conflict|contradict|disagree|inconsistent)\b", re.I),
        "conflict marker",
    ),
    (
        QueryIntent.REVISION,
        re.compile(r"\b(changed?|revision|version\s+\d+|newer|older)\b", re.I),
        "revision marker",
    ),
    (
        QueryIntent.COMPARISON,
        re.compile(r"\b(compare|comparison|versus|\bvs\.?\b|difference between)\b", re.I),
        "comparison marker",
    ),
    (
        QueryIntent.LOCATION,
        re.compile(r"^(where|which page|what section)\b", re.I),
        "location question",
    ),
    (
        QueryIntent.MISSING_INFORMATION,
        re.compile(r"\b(missing|not specified|must be clarified|unknown)\b", re.I),
        "missing-information marker",
    ),
    (QueryIntent.LIST, re.compile(r"^(list|which|what are|enumerate)\b", re.I), "list question"),
    (
        QueryIntent.SYNTHESIS,
        re.compile(r"\b(summarize|synthesi[sz]e|across all|overall)\b", re.I),
        "synthesis marker",
    ),
)


def classify_intent(
    question: str,
    *,
    has_conversation_context: bool = False,
    model: IntentModel | None = None,
) -> IntentClassification:
    value = " ".join(question.split())
    lowered = value.casefold()
    if len(value) < 3:
        return _ambiguous((QueryIntent.DIRECT_FACT,), "question too short")
    if re.search(r"\b(that|it|this|those|they|them)\b", lowered):
        if has_conversation_context:
            return IntentClassification(
                intent=QueryIntent.FOLLOW_UP,
                classifier_type="rule",
                classifier_version=INTENT_POLICY_VERSION,
                decision_reason="bounded conversational reference",
            )
        return _ambiguous((QueryIntent.FOLLOW_UP, QueryIntent.DIRECT_FACT), "missing referent")
    matches = [(intent, reason) for intent, pattern, reason in _RULES if pattern.search(value)]
    if len(matches) == 1:
        intent, reason = matches[0]
        return IntentClassification(
            intent=intent,
            classifier_type="rule",
            classifier_version=INTENT_POLICY_VERSION,
            decision_reason=reason,
        )
    if len(matches) > 1:
        if model is not None:
            result = model.classify(value)
            if result.intent not in {intent for intent, _ in matches}:
                return _ambiguous(tuple(intent for intent, _ in matches), "invalid model choice")
            return result.model_copy(
                update={"classifier_type": "model", "classifier_version": INTENT_POLICY_VERSION}
            )
        return _ambiguous(tuple(intent for intent, _ in matches), "multiple intent markers")
    if re.match(r"^(who|what|when|how many|is|does|do|state|give)\b", value, re.I):
        return IntentClassification(
            intent=QueryIntent.DIRECT_FACT,
            classifier_type="rule",
            classifier_version=INTENT_POLICY_VERSION,
            decision_reason="direct question form",
        )
    if model is not None:
        return model.classify(value).model_copy(
            update={"classifier_type": "model", "classifier_version": INTENT_POLICY_VERSION}
        )
    return _ambiguous((QueryIntent.DIRECT_FACT, QueryIntent.SYNTHESIS), "no decisive rule")


def _ambiguous(candidates: tuple[QueryIntent, ...], reason: str) -> IntentClassification:
    return IntentClassification(
        intent=candidates[0],
        classifier_type="rule",
        classifier_version=INTENT_POLICY_VERSION,
        decision_reason=reason,
        ambiguous=True,
        candidate_intents=candidates,
        clarification_required=True,
    )
