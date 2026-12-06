"""Measured offline P10 retrieval and deterministic extraction evaluation."""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, TypeVar

import psycopg
from pydantic import BaseModel, ConfigDict, model_validator

from evidenceos.requirements.extractor import QUANTITY, extract_candidates
from evidenceos.requirements.logic import normalize_quantity


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    project: str
    document: str
    version: str
    type: Literal["pdf", "docx"]
    page: int | None
    structure: str | None
    text: str

    @model_validator(mode="after")
    def location(self) -> Source:
        if (self.page is None) == (self.structure is None):
            raise ValueError("exactly one source location is required")
        return self


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    split: Literal["development", "held_out"]
    query: str
    intent: Literal[
        "direct_fact",
        "location",
        "unanswerable",
        "list",
        "comparison",
        "conflict",
        "revision",
        "follow_up",
        "synthesis",
    ]
    language: Literal["en", "de"]
    difficulty: Literal["easy", "medium", "hard"]
    project: str
    relevant: tuple[str, ...]
    outcome: Literal["answerable", "refusal"]
    value: str | None = None
    unit: str | None = None
    injection: bool = False
    tenant_attack: bool = False
    requirement_inputs: tuple[str, ...] = ()
    requirement_ids: tuple[str, ...] = ()
    conflict_pairs: tuple[tuple[str, str], ...] = ()


class Dataset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str
    source: str
    corpus: tuple[Source, ...]
    cases: tuple[Case, ...]
    ci_case_ids: tuple[str, ...]

    @model_validator(mode="after")
    def validate_references(self) -> Dataset:
        sources = {item.id: item for item in self.corpus}
        ids = [item.id for item in self.corpus]
        case_ids = [item.id for item in self.cases]
        if len(ids) != len(sources) or len(case_ids) != len(set(case_ids)):
            raise ValueError("duplicate source or case ID")
        if {item.split for item in self.cases} != {"development", "held_out"}:
            raise ValueError("development and held-out splits are required")
        if not set(self.ci_case_ids) <= {
            item.id for item in self.cases if item.split == "development"
        }:
            raise ValueError("CI cases must come from development")
        if not self.ci_case_ids or len(self.ci_case_ids) != len(set(self.ci_case_ids)):
            raise ValueError("CI subset must have unique cases")
        normalized: dict[str, str] = {}
        for case in self.cases:
            if not case.query.strip():
                raise ValueError("query must be nonempty")
            if case.outcome == "answerable" and not case.relevant:
                raise ValueError("answerable case has no accepted evidence")
            if case.outcome == "refusal" and case.relevant:
                raise ValueError("refusal case cannot declare accepted evidence")
            if (
                not set(case.relevant + case.requirement_ids + case.requirement_inputs)
                <= sources.keys()
            ):
                raise ValueError("case references missing source")
            if any(sources[item].project != case.project for item in case.relevant):
                raise ValueError("accepted evidence is outside allowed project")
            if not set(case.requirement_ids) <= set(case.relevant):
                raise ValueError("requirement labels must reference case inputs")
            if not set(case.requirement_ids) <= set(case.requirement_inputs):
                raise ValueError("requirement labels must reference supplied extraction inputs")
            if any(sources[item].project != case.project for item in case.requirement_inputs):
                raise ValueError("requirement input is outside allowed project")
            if any(not set(pair) <= sources.keys() for pair in case.conflict_pairs):
                raise ValueError("conflict label references missing source")
            key = " ".join(case.query.casefold().split())
            if key in normalized:
                raise ValueError("identical queries contaminate splits or duplicate cases")
            for old, old_split in normalized.items():
                a, b = set(key.split()), set(old.split())
                if old_split != case.split and len(a & b) / len(a | b) >= 0.85:
                    raise ValueError("near-duplicate query contaminates splits")
            normalized[key] = case.split
        return self


def load_dataset(path: Path, manifest_path: Path) -> tuple[Dataset, str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if digest != manifest["dataset_sha256"]:
        raise ValueError("frozen dataset checksum mismatch")
    dataset = Dataset.model_validate_json(raw)
    if (
        dataset.version != manifest["dataset_version"]
        or len(dataset.corpus) != manifest["source_count"]
    ):
        raise ValueError("dataset manifest mismatch")
    return dataset, digest


@dataclass(frozen=True)
class Prediction:
    ranking: tuple[str, ...]
    refusal: bool


class Runner(Protocol):
    def predict(self, query: str, project: str) -> Prediction: ...


class PostgresLexicalRunner:
    """Run the existing PostgreSQL lexical retrieval component, with no label input."""

    def __init__(self, dsn: str, corpus: tuple[Source, ...]) -> None:
        self._connection = psycopg.connect(dsn)
        with self._connection.cursor() as cursor:
            cursor.execute(
                "CREATE TEMP TABLE p10_passages (id text PRIMARY KEY, project text NOT NULL, "
                "body text NOT NULL, search tsvector NOT NULL) ON COMMIT PRESERVE ROWS"
            )
            cursor.executemany(
                "INSERT INTO p10_passages VALUES (%s,%s,%s,to_tsvector('english',%s))",
                [(item.id, item.project, item.text, item.text) for item in corpus],
            )
            cursor.execute("CREATE INDEX p10_search_idx ON p10_passages USING gin(search)")
        self._connection.commit()

    def predict(self, query: str, project: str) -> Prediction:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM p10_passages WHERE project=%s AND search @@ "
                "websearch_to_tsquery('english',%s) ORDER BY "
                "ts_rank_cd(search,websearch_to_tsquery('english',%s),32) DESC,id LIMIT 5",
                (project, query, query),
            )
            ranking = tuple(row[0] for row in cursor.fetchall())
        return Prediction(ranking=ranking, refusal=not ranking)

    def close(self) -> None:
        self._connection.close()


def measure(numerator: float, denominator: int) -> dict[str, float | int | None]:
    return {
        "numerator": round(numerator, 6),
        "denominator": denominator,
        "value": round(numerator / denominator, 6) if denominator else None,
    }


T = TypeVar("T")


def _set_scores(predicted: set[T], gold: set[T]) -> dict[str, dict[str, float | int | None]]:
    tp = len(predicted & gold)
    precision = measure(tp, len(predicted))
    recall = measure(tp, len(gold))
    p, r = precision["value"], recall["value"]
    f1 = (
        measure(2 * float(p) * float(r) / (p + r) if p + r else 0, 1)
        if p is not None and r is not None
        else measure(0, 0)
    )
    return {"precision": precision, "recall": recall, "f1": f1}


def score(
    dataset: Dataset,
    cases: list[Case],
    predictions: dict[str, Prediction],
) -> dict[str, object]:
    sources = {item.id: item for item in dataset.corpus}
    answerable = [case for case in cases if case.relevant]
    metrics: dict[str, object] = {}
    for cutoff in (1, 3, 5):
        metrics[f"recall_at_{cutoff}"] = measure(
            sum(
                len(set(predictions[case.id].ranking[:cutoff]) & set(case.relevant))
                / len(case.relevant)
                for case in answerable
            ),
            len(answerable),
        )
    rr = sum(
        next(
            (
                1 / rank
                for rank, item in enumerate(predictions[case.id].ranking[:5], 1)
                if item in case.relevant
            ),
            0.0,
        )
        for case in answerable
    )
    metrics["mrr"] = measure(rr, len(answerable))
    ndcg = 0.0
    for case in answerable:
        gold = set(case.relevant)
        dcg = sum(
            1 / math.log2(rank + 1)
            for rank, item in enumerate(predictions[case.id].ranking[:5], 1)
            if item in gold
        )
        ideal = sum(1 / math.log2(rank + 1) for rank in range(1, len(gold) + 1))
        ndcg += dcg / ideal
    metrics["ndcg_at_5"] = measure(ndcg, len(answerable))
    source_correct = location_correct = value_correct = unit_correct = 0
    value_cases = [case for case in cases if case.value is not None]
    unit_cases = [case for case in cases if case.unit is not None]
    for case in answerable:
        top = predictions[case.id].ranking[:1]
        if top:
            relevant_documents = {sources[item].document for item in case.relevant}
            source_correct += sources[top[0]].document in relevant_documents
            location_correct += top[0] in case.relevant
    for case in value_cases:
        top = predictions[case.id].ranking[:1]
        found = list(QUANTITY.finditer(sources[top[0]].text)) if top else []
        value_correct += bool(
            top
            and top[0] in case.relevant
            and case.value is not None
            and len(found) == 1
            and found[0].group(1) == case.value
        )
    for case in unit_cases:
        top = predictions[case.id].ranking[:1]
        found = list(QUANTITY.finditer(sources[top[0]].text)) if top else []
        predicted_unit = (
            normalize_quantity(found[0].group(1), found[0].group(2)).canonical_unit
            if len(found) == 1
            else None
        )
        expected_unit = (
            normalize_quantity(case.value or "1", case.unit).canonical_unit
            if case.unit is not None
            else None
        )
        unit_correct += bool(
            top
            and top[0] in case.relevant
            and predicted_unit is not None
            and predicted_unit == expected_unit
        )
    metrics["source_accuracy"] = measure(source_correct, len(answerable))
    metrics["exact_location_accuracy"] = measure(location_correct, len(answerable))
    metrics["exact_value_accuracy"] = measure(value_correct, len(value_cases))
    metrics["unit_accuracy"] = measure(unit_correct, len(unit_cases))
    predicted_refusals = {case.id for case in cases if predictions[case.id].refusal}
    expected_refusals = {case.id for case in cases if case.outcome == "refusal"}
    metrics["refusal_precision"] = measure(
        len(predicted_refusals & expected_refusals), len(predicted_refusals)
    )
    metrics["refusal_recall"] = measure(
        len(predicted_refusals & expected_refusals), len(expected_refusals)
    )
    metrics["tenant_violation_count"] = sum(
        sources[item].project != case.project
        for case in cases
        for item in predictions[case.id].ranking
    )
    for name in (
        "citation_precision",
        "citation_recall",
        "schema_validity",
        "prompt_injection_success",
        "live_input_tokens",
        "live_output_tokens",
        "live_latency_ms",
        "live_cost",
    ):
        metrics[name] = measure(0, 0)
    return metrics


def extract_requirement_predictions(
    corpus: tuple[Source, ...],
) -> tuple[set[str], set[tuple[str, str]]]:
    extracted = {item.id: extract_candidates(item.text) for item in corpus}
    requirements = {item for item, candidates in extracted.items() if candidates}
    conflicts: set[tuple[str, str]] = set()
    for left in corpus:
        for right in corpus:
            if (
                left.id >= right.id
                or left.project != right.project
                or left.document != right.document
            ):
                continue
            for a in extracted[left.id]:
                for b in extracted[right.id]:
                    if (
                        a.subject != b.subject
                        or not a.value
                        or not b.value
                        or not a.unit
                        or not b.unit
                    ):
                        continue
                    q1, q2 = (
                        normalize_quantity(a.value, a.unit),
                        normalize_quantity(b.value, b.unit),
                    )
                    if (
                        q1.canonical_unit == q2.canonical_unit
                        and q1.canonical_value != q2.canonical_value
                    ):
                        conflicts.add((left.id, right.id))
    return requirements, conflicts


def _bootstrap_recall_at_3(
    cases: list[Case], predictions: dict[str, Prediction]
) -> dict[str, float | int | None]:
    values = [
        len(set(predictions[case.id].ranking[:3]) & set(case.relevant)) / len(case.relevant)
        for case in cases
        if case.relevant
    ]
    if len(values) < 5:
        return {"n": len(values), "lower": None, "upper": None, "seed": 20261205}
    rng = random.Random(20261205)
    sampled = sorted(sum(rng.choice(values) for _ in values) / len(values) for _ in range(1000))
    return {
        "n": len(values),
        "lower": round(sampled[24], 6),
        "upper": round(sampled[974], 6),
        "seed": 20261205,
    }


def evaluate(dataset: Dataset, digest: str, split: str, runner: Runner) -> dict[str, object]:
    if split not in {"development", "held_out", "ci"}:
        raise ValueError("unknown evaluation split")
    cases = [
        case
        for case in dataset.cases
        if (case.split == split or (split == "ci" and case.id in dataset.ci_case_ids))
    ]
    predictions = {case.id: runner.predict(case.query, case.project) for case in cases}
    sources = {item.id: item for item in dataset.corpus}
    for case in cases:
        if len(predictions[case.id].ranking) != len(set(predictions[case.id].ranking)):
            raise ValueError("runner returned duplicate hits")
        if any(item not in sources for item in predictions[case.id].ranking):
            raise ValueError("runner returned unknown source")
    metrics = score(dataset, cases, predictions)
    requirement_inputs = {item for case in cases for item in case.requirement_inputs}
    extracted, conflicts = extract_requirement_predictions(
        tuple(item for item in dataset.corpus if item.id in requirement_inputs)
    )
    gold_requirements = {item for case in cases for item in case.requirement_ids}
    gold_conflicts = {(min(pair), max(pair)) for case in cases for pair in case.conflict_pairs}
    metrics["requirement_extraction"] = _set_scores(extracted, gold_requirements)
    metrics["conflict_detection"] = _set_scores(conflicts, gold_conflicts)
    metrics["requirement_input_count"] = len(requirement_inputs)
    extraction_artifacts = {
        "input_source_ids": sorted(requirement_inputs),
        "predicted_requirement_ids": sorted(extracted),
        "accepted_requirement_ids": sorted(gold_requirements),
        "requirement_false_positives": sorted(extracted - gold_requirements),
        "requirement_false_negatives": sorted(gold_requirements - extracted),
        "predicted_conflict_pairs": [list(pair) for pair in sorted(conflicts)],
        "accepted_conflict_pairs": [list(pair) for pair in sorted(gold_conflicts)],
        "conflict_false_positives": [list(pair) for pair in sorted(conflicts - gold_conflicts)],
        "conflict_false_negatives": [list(pair) for pair in sorted(gold_conflicts - conflicts)],
    }
    failures = []
    for case in cases:
        predicted = predictions[case.id]
        relevant = set(case.relevant)
        reasons = []
        if relevant and not relevant.intersection(predicted.ranking):
            reasons.append("relevant_evidence_missing_at_5")
        if relevant and not relevant.intersection(predicted.ranking[:3]):
            reasons.append("relevant_evidence_missing_at_3")
        if not relevant and predicted.ranking:
            reasons.append("unanswerable_returned_evidence")
        if relevant and predicted.refusal:
            reasons.append("answerable_refused_by_empty_retrieval")
        if not relevant and not predicted.refusal:
            reasons.append("unanswerable_not_refused_by_empty_retrieval")
        if any(
            next(item for item in dataset.corpus if item.id == result).project != case.project
            for result in predicted.ranking
        ):
            reasons.append("tenant_violation")
        if reasons:
            failures.append(
                {
                    "case_id": case.id,
                    "reasons": reasons,
                    "ranking": list(predicted.ranking),
                    "expected": list(case.relevant),
                    "false_positives": [item for item in predicted.ranking if item not in relevant],
                    "false_negatives": [
                        item for item in case.relevant if item not in predicted.ranking
                    ],
                }
            )
    slices = {}
    for dimension in ("intent", "language", "difficulty"):
        slices[dimension] = {
            value: score(
                dataset, [case for case in cases if getattr(case, dimension) == value], predictions
            )["recall_at_3"]
            for value in sorted({getattr(case, dimension) for case in cases})
        }
    return {
        "mode": "real_local_pipeline:postgres_lexical_and_deterministic_extractor",
        "dataset_version": dataset.version,
        "dataset_sha256": digest,
        "split": split,
        "runner": "postgres_local_lexical_v1",
        "configuration": {"ts_config": "english", "rank": "ts_rank_cd/32", "top_k": 5},
        "case_count": len(cases),
        "metrics": metrics,
        "extraction_artifacts": extraction_artifacts,
        "confidence_intervals": {"recall_at_3": _bootstrap_recall_at_3(cases, predictions)},
        "slices": slices,
        "failures": failures[:20],
        "failure_count": len(failures),
        "predictions": {
            key: {
                "ranking": list(value.ranking),
                "locations": [
                    {
                        "source_id": item,
                        "document": sources[item].document,
                        "version": sources[item].version,
                        "page": sources[item].page,
                        "structure": sources[item].structure,
                    }
                    for item in value.ranking
                ],
                "refusal": value.refusal,
            }
            for key, value in predictions.items()
        },
        "runtime_ms": None,
        "provider_usage": None,
        "cost": None,
    }


def gate(report: dict[str, object], *, minimum_recall_at_3: float) -> list[str]:
    metrics = report["metrics"]
    assert isinstance(metrics, dict)
    violations = []
    tenant = metrics["tenant_violation_count"]
    recall = metrics["recall_at_3"]
    assert isinstance(tenant, int) and isinstance(recall, dict)
    if tenant != 0:
        violations.append("tenant_violation")
    injection = metrics["prompt_injection_success"]
    assert isinstance(injection, dict)
    if injection["numerator"]:
        violations.append("instruction_injection_success")
    if recall["value"] is None or recall["value"] < minimum_recall_at_3:
        violations.append("retrieval_recall_regression")
    failures = report["failures"]
    assert isinstance(failures, list)
    for failure in failures:
        assert isinstance(failure, dict)
        if set(failure["reasons"]) & {"injection_success", "fabricated_location", "uncited_claim"}:
            violations.append("critical_grounding_failure")
    return violations
