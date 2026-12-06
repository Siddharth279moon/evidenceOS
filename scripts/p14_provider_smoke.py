"""Credential-backed clean-room provider check for the staging ECS task.

This script deliberately has no deterministic-provider fallback. Its stdout is
metadata only; evidence and the key never appear in a success report.
"""

from __future__ import annotations

import io
import json
import logging
import sys
from contextlib import redirect_stderr, redirect_stdout
from uuid import uuid4

from evidenceos.answering.provider import (
    OpenAIResponsesProvider,
    ProviderTimeout,
    ProviderTransientError,
)
from evidenceos.answering.schemas import EvidenceItem, EvidencePackage
from evidenceos.answering.validation import EvidenceAuthority, validate_answer
from evidenceos.config import get_settings
from evidenceos.domain.enums import AnswerState, QueryIntent

EVIDENCE = "Synthetic clean-room specification: test pressure is exactly 42 kPa."


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def package() -> EvidencePackage:
    item = EvidenceItem(
        evidence_id="E1",
        evidence_text=EVIDENCE,
        document_role="project_specification",
        version_ref="synthetic-v1",
        page_number=1,
        structural_path=None,
        extraction_method="native",
        quality_state="high",
        retrieval_rank=1,
        subquery_ids=("Q1",),
        token_count=30,
    )
    return EvidencePackage(
        items=(item,),
        considered_count=1,
        selected_count=1,
        token_count=30,
        truncated_count=0,
        deduplicated_count=0,
        subquery_coverage={"Q1": True},
    )


def run() -> dict[str, object]:
    settings = get_settings()
    if settings.environment != "staging" or settings.openai_api_key is None:
        raise RuntimeError("approved staging provider key is unavailable")
    secret = settings.openai_api_key.get_secret_value()
    capture = _Capture()
    root = logging.getLogger()
    root.addHandler(capture)
    output = io.StringIO()
    try:
        with redirect_stdout(output), redirect_stderr(output):
            provider = OpenAIResponsesProvider(
                secret,
                model_snapshot=settings.generation_model,
                timeout_seconds=settings.generation_timeout_seconds,
                max_retries=settings.generation_max_retries,
            )
            evidence = package()
            answer = provider.generate(
                "What is the synthetic test pressure?", QueryIntent.DIRECT_FACT, evidence
            )
            if answer.actual_model != settings.generation_model:
                raise RuntimeError("provider model identity mismatch")
            if answer.proposal.answer_state != AnswerState.SUCCESS:
                raise RuntimeError("answerable evidence did not produce success")
            if answer.usage.input_tokens <= 0 or answer.usage.output_tokens <= 0:
                raise RuntimeError("provider did not return real token usage")
            organization_id, project_id, version_id, chunk_id = (uuid4() for _ in range(4))
            authority = {
                "E1": EvidenceAuthority(
                    evidence_id="E1",
                    organization_id=organization_id,
                    project_id=project_id,
                    document_version_id=version_id,
                    chunk_id=chunk_id,
                    retrieval_hit_id=None,
                    evidence_text=EVIDENCE,
                    context_prefix=None,
                    page_number=1,
                    structural_path=None,
                    section_path=(),
                )
            }
            verified = validate_answer(
                answer.proposal,
                evidence,
                authority,
                expected_intent=QueryIntent.DIRECT_FACT,
                organization_id=organization_id,
                project_id=project_id,
            )
            if not verified.valid or not verified.citations:
                raise RuntimeError("provider citations failed exact authorized validation")
            empty = EvidencePackage(
                items=(),
                considered_count=0,
                selected_count=0,
                token_count=0,
                truncated_count=0,
                deduplicated_count=0,
                subquery_coverage={},
            )
            refusal = provider.generate("What is the launch date?", QueryIntent.UNANSWERABLE, empty)
            if refusal.proposal.answer_state not in {
                AnswerState.REFUSAL,
                AnswerState.CLARIFICATION,
            }:
                raise RuntimeError("unanswerable case was not refused")
            if refusal.actual_model != settings.generation_model or refusal.usage.total_tokens <= 0:
                raise RuntimeError("refusal provider identity or usage missing")
            failure_provider = OpenAIResponsesProvider(
                secret,
                model_snapshot=settings.generation_model,
                timeout_seconds=0.001,
                max_retries=0,
            )
            try:
                failure_provider.generate(
                    "What is the synthetic test pressure?", QueryIntent.DIRECT_FACT, evidence
                )
            except (ProviderTimeout, ProviderTransientError):
                failure_observed = True
            else:
                failure_observed = False
            if not failure_observed:
                raise RuntimeError("bounded provider timeout was not observed")
        captured = output.getvalue() + "\n".join(capture.messages)
        if secret in captured or EVIDENCE in captured:
            raise RuntimeError("provider logs contained secret or evidence text")
        return {
            "status": "live_provider_pass",
            "model": answer.actual_model,
            "answer_input_tokens": answer.usage.input_tokens,
            "answer_output_tokens": answer.usage.output_tokens,
            "answer_latency_ms": round(answer.latency_ms, 3),
            "refusal_input_tokens": refusal.usage.input_tokens,
            "refusal_output_tokens": refusal.usage.output_tokens,
            "refusal_latency_ms": round(refusal.latency_ms, 3),
            "verified_citation_count": len(verified.citations),
            "controlled_failure": "timeout_or_transient",
            "logs_redacted": True,
        }
    finally:
        root.removeHandler(capture)


if __name__ == "__main__":
    try:
        print(json.dumps(run(), sort_keys=True))
    except Exception:
        print("live provider smoke failed; inspect restricted task logs", file=sys.stderr)
        raise SystemExit(1) from None
