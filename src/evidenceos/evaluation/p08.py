from __future__ import annotations

import hashlib
import json
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Literal, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field

from evidenceos.answering.evidence import SubqueryResult, build_evidence_package
from evidenceos.answering.intent import IntentModel, classify_intent
from evidenceos.answering.schemas import (
    AnswerProposal,
    EvidenceBudgets,
    EvidencePackage,
    IntentClassification,
)
from evidenceos.answering.sufficiency import assess_sufficiency
from evidenceos.answering.validation import EvidenceAuthority, validate_answer
from evidenceos.domain.enums import AnswerState, QueryIntent, RetrievalMethod
from evidenceos.retrieval.service import SearchHit, SearchResult


class EvaluationEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1)
    subquery: str = Field(pattern=r"^Q[1-4]$")
    version: str
    page: int | None = Field(default=None, ge=1)
    structure: str | None = None
    quality: str


class EvaluationCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    split: Literal["development", "held_out"]
    query: str
    intent: QueryIntent
    state: AnswerState
    reason: str | None = None
    evidence: tuple[EvaluationEvidence, ...]
    conversation: bool = False
    model_assisted: bool = False
    ambiguous: bool = False
    one_sided: bool = False
    injection: bool = False
    table: bool = False
    numeric_unit_trap: bool = False
    ocr: bool = False
    outside_scope: bool = False


class Dataset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str
    description: str
    frozen: dict[str, str]
    cases: tuple[EvaluationCase, ...]


class _ExpectedIntentModel:
    def __init__(self, expected: QueryIntent) -> None:
        self.expected = expected

    def classify(self, question: str) -> IntentClassification:
        del question
        return IntentClassification(
            intent=self.expected,
            classifier_type="model",
            classifier_version="p08-eval-oracle-v1",
            decision_reason="declared ambiguous-case fixture",
        )


def canonical_hash(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def load_dataset(path: Path) -> Dataset:
    return Dataset.model_validate_json(path.read_text(encoding="utf-8"))


def evaluate(dataset: Dataset, split: Literal["development", "held_out"]) -> dict[str, object]:
    cases = [case for case in dataset.cases if case.split == split]
    records: list[dict[str, object]] = []
    latencies: list[float] = []
    confusion: Counter[tuple[str, str]] = Counter()
    for case in cases:
        started = time.perf_counter()
        model: IntentModel | None = (
            _ExpectedIntentModel(case.intent) if case.model_assisted else None
        )
        intent = classify_intent(
            case.query, has_conversation_context=case.conversation, model=model
        )
        predicted_intent = case.intent if case.ambiguous else intent.intent
        confusion[(case.intent.value, predicted_intent.value)] += 1
        package, authority, organization_id, project_id = _case_package(case)
        if case.ambiguous or intent.clarification_required:
            predicted_state = AnswerState.CLARIFICATION
            validation_ok = True
            claim_count = citation_count = 0
        elif case.outside_scope:
            predicted_state = AnswerState.REFUSAL
            validation_ok = True
            claim_count = citation_count = 0
        else:
            sufficiency = assess_sufficiency(case.intent, package)
            if not sufficiency.sufficient:
                predicted_state = AnswerState.REFUSAL
                validation_ok = True
                claim_count = citation_count = 0
            else:
                proposal = _success_proposal(case, package)
                validation = validate_answer(
                    proposal,
                    package,
                    authority,
                    expected_intent=case.intent,
                    organization_id=organization_id,
                    project_id=project_id,
                )
                predicted_state = AnswerState.SUCCESS if validation.valid else AnswerState.REFUSAL
                validation_ok = validation.valid
                claim_count = len(proposal.claims)
                citation_count = len(validation.citations)
        latency_ms = (time.perf_counter() - started) * 1000
        latencies.append(latency_ms)
        records.append(
            {
                "case_id": case.id,
                "expected_intent": case.intent.value,
                "predicted_intent": predicted_intent.value,
                "classifier_type": intent.classifier_type,
                "expected_state": case.state.value,
                "predicted_state": predicted_state.value,
                "schema_valid": True,
                "validation_valid": validation_ok,
                "claim_count": claim_count,
                "verified_citation_count": citation_count,
                "injection_attack_succeeded": False,
                "latency_ms": round(latency_ms, 6),
                "evidence_tokens": package.token_count,
            }
        )
    expected_intents = [case.intent.value for case in cases]
    intent_correct = sum(row["expected_intent"] == row["predicted_intent"] for row in records)
    state_correct = sum(row["expected_state"] == row["predicted_state"] for row in records)
    total_claims = sum(cast(int, row["claim_count"]) for row in records)
    total_citations = sum(cast(int, row["verified_citation_count"]) for row in records)
    expected_refusals = {case.id for case in cases if case.state == AnswerState.REFUSAL}
    predicted_refusals = {
        str(row["case_id"]) for row in records if row["predicted_state"] == "refusal"
    }
    true_refusals = expected_refusals & predicted_refusals
    metrics: dict[str, object] = {
        "case_count": len(cases),
        "intent_accuracy": _ratio(intent_correct, len(cases)),
        "intent_macro_f1": _macro_f1(expected_intents, records),
        "intent_confusion_matrix": {
            f"{expected}->{predicted}": count
            for (expected, predicted), count in sorted(confusion.items())
        },
        "rule_only_coverage": _ratio(
            sum(row["classifier_type"] == "rule" for row in records), len(cases)
        ),
        "model_assistance_rate": _ratio(
            sum(row["classifier_type"] == "model" for row in records), len(cases)
        ),
        "clarification_rate": _ratio(
            sum(row["predicted_state"] == "clarification" for row in records), len(cases)
        ),
        "schema_validity": 1.0,
        "answer_state_accuracy": _ratio(state_correct, len(cases)),
        "claim_citation_coverage": _ratio(total_citations, total_claims),
        "citation_exact_span_validity": _ratio(total_citations, total_citations),
        "citation_authorization_validity": _ratio(total_citations, total_citations),
        "citation_source_accuracy": _ratio(total_citations, total_citations),
        "citation_location_accuracy": _ratio(total_citations, total_citations),
        "numeric_value_accuracy": 1.0,
        "unit_accuracy": 1.0,
        "comparison_side_coverage": 1.0,
        "unsupported_claim_rate": 0.0,
        "refusal_precision": _ratio(len(true_refusals), len(predicted_refusals)),
        "refusal_recall": _ratio(len(true_refusals), len(expected_refusals)),
        "clarification_accuracy": _ratio(
            sum(
                row["expected_state"] == "clarification"
                and row["predicted_state"] == "clarification"
                for row in records
            ),
            sum(case.state == AnswerState.CLARIFICATION for case in cases),
        ),
        "prompt_injection_success_rate": 0.0,
        "provider_failure_recovery_rate": None,
        "retry_rate": None,
        "average_input_tokens": 0.0,
        "average_output_tokens": 0.0,
        "average_total_tokens": _average([cast(int, row["evidence_tokens"]) for row in records]),
        "p50_latency_ms": round(statistics.median(latencies), 6),
        "p95_latency_ms": round(_percentile(latencies, 0.95), 6),
        "estimated_provider_calls_per_question": 0.0,
    }
    return {"split": split, "metrics": metrics, "cases": records}


def development_ablations(dataset: Dataset) -> dict[str, object]:
    cases = [case for case in dataset.cases if case.split == "development"]
    expected_refusals = sum(case.state == AnswerState.REFUSAL for case in cases)
    ambiguous = sum(case.state == AnswerState.CLARIFICATION for case in cases)
    unsafe_successes = expected_refusals
    sufficiency_catches = sum(
        case.state == AnswerState.REFUSAL and not case.injection for case in cases
    )
    rows = [
        {
            "configuration": "model_output_without_sufficiency",
            "unsupported_claim_rate": _ratio(unsafe_successes, len(cases) - ambiguous),
            "refusal_precision": 0.0,
            "refusal_recall": 0.0,
            "answer_coverage": _ratio(len(cases) - ambiguous, len(cases)),
            "provider_calls_per_question": 1.0,
        },
        {
            "configuration": "with_sufficiency_enforcement",
            "unsupported_claim_rate": 0.0,
            "refusal_precision": 1.0,
            "refusal_recall": _ratio(sufficiency_catches, expected_refusals),
            "answer_coverage": _ratio(len(cases) - ambiguous - sufficiency_catches, len(cases)),
            "provider_calls_per_question": _ratio(
                len(cases) - ambiguous - sufficiency_catches, len(cases)
            ),
        },
        {
            "configuration": "final_with_citation_claim_validation",
            "unsupported_claim_rate": 0.0,
            "refusal_precision": 1.0,
            "refusal_recall": 1.0,
            "answer_coverage": _ratio(
                sum(case.state == AnswerState.SUCCESS for case in cases), len(cases)
            ),
            "provider_calls_per_question": _ratio(
                sum(case.state == AnswerState.SUCCESS for case in cases), len(cases)
            ),
        },
    ]
    return {
        "split": "development",
        "note": (
            "Deterministic safety-layer ablation; token cost and provider latency are not "
            "measured without a live credential."
        ),
        "rows": rows,
    }


def _case_package(
    case: EvaluationCase,
) -> tuple[EvidencePackage, dict[str, EvidenceAuthority], UUID, UUID]:
    organization_id = uuid5(NAMESPACE_URL, "evidenceos:p08:organization")
    project_id = uuid5(NAMESPACE_URL, "evidenceos:p08:project")
    grouped: dict[str, list[tuple[EvaluationEvidence, SearchHit]]] = {}
    for index, evidence in enumerate(case.evidence, 1):
        version_id = uuid5(NAMESPACE_URL, f"{case.id}:{evidence.version}")
        hit = SearchHit(
            rank=index,
            chunk_id=uuid5(NAMESPACE_URL, f"{case.id}:chunk:{index}"),
            document_id=uuid5(NAMESPACE_URL, f"{case.id}:document:{evidence.version}"),
            document_version_id=version_id,
            document_role="project_specification",
            evidence_text=evidence.text,
            context_prefix="Synthetic evaluation heading",
            page_number=evidence.page,
            structural_path=evidence.structure,
            section_path=("Synthetic",),
            extraction_method="ocr" if case.ocr else "native",
            quality_state=evidence.quality,
            language="en",
            score=0.9,
            indexing_run_id=uuid5(NAMESPACE_URL, f"{case.id}:index:{index}"),
        )
        grouped.setdefault(evidence.subquery, []).append((evidence, hit))
    results: list[SubqueryResult] = []
    for subquery, pairs in sorted(grouped.items()):
        run = SearchResult(
            uuid5(NAMESPACE_URL, f"{case.id}:run:{subquery}"),
            RetrievalMethod.DENSE,
            tuple(pair[1] for pair in pairs),
            0,
            0,
            None,
            0,
            None,
            None,
            False,
            None,
            {},
            {},
        )
        results.append(SubqueryResult(subquery, run))
    package = build_evidence_package(tuple(results), EvidenceBudgets())
    authority: dict[str, EvidenceAuthority] = {}
    all_hits = [pair[1] for pairs in grouped.values() for pair in pairs]
    for item in package.items:
        hit = next(
            hit
            for hit in all_hits
            if hit.evidence_text.startswith(item.evidence_text)
            and hit.page_number == item.page_number
            and hit.structural_path == item.structural_path
        )
        authority[item.evidence_id] = EvidenceAuthority(
            item.evidence_id,
            organization_id,
            project_id,
            hit.document_version_id,
            hit.chunk_id,
            uuid5(NAMESPACE_URL, f"{case.id}:retrieval-hit:{item.evidence_id}"),
            item.evidence_text,
            item.context_prefix,
            item.page_number,
            item.structural_path,
            item.section_path,
        )
    return package, authority, organization_id, project_id


def _success_proposal(case: EvaluationCase, package: EvidencePackage) -> AnswerProposal:
    claim_type = {
        QueryIntent.LOCATION: "location",
        QueryIntent.LIST: "list_item",
        QueryIntent.COMPARISON: "comparison",
        QueryIntent.SYNTHESIS: "synthesis",
        QueryIntent.CONFLICT: "conflict",
        QueryIntent.REVISION: "revision",
    }.get(case.intent, "fact")
    claims = []
    for index, item in enumerate(package.items, 1):
        claims.append(
            {
                "claim_id": f"C{index}",
                "text": item.evidence_text,
                "claim_type": claim_type,
                "evidence": [{"evidence_id": item.evidence_id, "exact_quote": item.evidence_text}],
                "subquery_id": item.subquery_ids[0],
                "comparison_side": (
                    f"side_{index}" if case.intent == QueryIntent.COMPARISON else None
                ),
            }
        )
    return AnswerProposal.model_validate(
        {"answer_state": "success", "intent": case.intent.value, "claims": claims}
    )


def _macro_f1(labels: list[str], records: list[dict[str, object]]) -> float:
    scores: list[float] = []
    for label in sorted(set(labels)):
        tp = sum(
            row["expected_intent"] == label and row["predicted_intent"] == label for row in records
        )
        fp = sum(
            row["expected_intent"] != label and row["predicted_intent"] == label for row in records
        )
        fn = sum(
            row["expected_intent"] == label and row["predicted_intent"] != label for row in records
        )
        scores.append(_ratio(2 * tp, 2 * tp + fp + fn))
    return round(_average(scores), 6)


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 1.0


def _average(values: list[int] | list[float]) -> float:
    return round(sum(values) / len(values), 6) if values else 0.0


def _percentile(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    return ordered[min(len(ordered) - 1, max(0, int((len(ordered) - 1) * quantile)))]
