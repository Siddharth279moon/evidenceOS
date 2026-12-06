from __future__ import annotations

import json
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, cast

import openai
from openai import OpenAI

from evidenceos.answering.evidence import serialize_untrusted_evidence
from evidenceos.answering.prompts import ANSWER_SCHEMA_VERSION, SYSTEM_INSTRUCTIONS
from evidenceos.answering.schemas import AnswerProposal, EvidencePackage
from evidenceos.domain.enums import AnswerState, QueryIntent


@dataclass(frozen=True)
class ProviderDescription:
    provider: str
    model_snapshot: str
    schema_version: str
    store: bool
    tools_enabled: bool
    reasoning_effort: str


@dataclass(frozen=True)
class UsageMetadata:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class ProviderResult:
    proposal: AnswerProposal
    provider_response_id: str | None
    actual_model: str
    status: str
    usage: UsageMetadata
    latency_ms: float
    retry_count: int


class ProviderError(RuntimeError):
    category = "provider_failure"
    retryable = False


class ProviderTimeout(ProviderError):
    category = "timeout"
    retryable = True


class ProviderTransientError(ProviderError):
    category = "transient"
    retryable = True


class ProviderMalformedOutput(ProviderError):
    category = "malformed_output"
    retryable = True


class ProviderSchemaError(ProviderError):
    category = "schema_invalid"
    retryable = True


class ProviderRefusal(ProviderError):
    category = "provider_refusal"


class ProviderIncomplete(ProviderError):
    category = "incomplete"
    retryable = True


class ProviderUnavailable(ProviderError):
    category = "not_configured"


class GenerationProvider(Protocol):
    def describe(self) -> ProviderDescription: ...

    def generate(
        self,
        question: str,
        intent: QueryIntent,
        evidence: EvidencePackage,
        conversation_context: tuple[str, ...] = (),
    ) -> ProviderResult: ...


class OpenAIResponsesProvider:
    def __init__(
        self,
        api_key: str,
        *,
        model_snapshot: str = "gpt-5.4-mini-2026-03-17",
        timeout_seconds: float = 20.0,
        max_output_tokens: int = 1200,
        max_retries: int = 1,
        client: OpenAI | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("OpenAI API key is required")
        if max_retries not in {0, 1}:
            raise ValueError("at most one provider retry is permitted")
        self.model_snapshot = model_snapshot
        self.timeout_seconds = timeout_seconds
        self.max_output_tokens = max_output_tokens
        self.max_retries = max_retries
        self.client = client or OpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=0)

    def describe(self) -> ProviderDescription:
        return ProviderDescription(
            "openai",
            self.model_snapshot,
            ANSWER_SCHEMA_VERSION,
            False,
            False,
            "low",
        )

    def generate(
        self,
        question: str,
        intent: QueryIntent,
        evidence: EvidencePackage,
        conversation_context: tuple[str, ...] = (),
    ) -> ProviderResult:
        payload = json.dumps(
            {
                "question": question,
                "intent": intent.value,
                "bounded_conversation_context": conversation_context,
                "evidence": json.loads(serialize_untrusted_evidence(evidence)),
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )
        started = time.perf_counter()
        last_error: ProviderError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.client.responses.parse(
                    model=self.model_snapshot,
                    instructions=SYSTEM_INSTRUCTIONS,
                    input=payload,
                    text_format=AnswerProposal,
                    store=False,
                    tools=[],
                    tool_choice="none",
                    parallel_tool_calls=False,
                    reasoning={"effort": "low"},
                    max_output_tokens=self.max_output_tokens,
                    timeout=self.timeout_seconds,
                )
                status = str(response.status)
                if status == "incomplete":
                    raise ProviderIncomplete("provider response incomplete")
                if status != "completed":
                    raise ProviderTransientError("provider response did not complete")
                if response.model != self.model_snapshot:
                    raise ProviderSchemaError("provider returned an unexpected model snapshot")
                proposal = response.output_parsed
                if proposal is None:
                    if _has_refusal(response.output):
                        raise ProviderRefusal("provider safety refusal")
                    raise ProviderMalformedOutput("provider returned no parsed output")
                return ProviderResult(
                    proposal=proposal,
                    provider_response_id=response.id,
                    actual_model=response.model,
                    status=status,
                    usage=_usage(response.usage),
                    latency_ms=(time.perf_counter() - started) * 1000,
                    retry_count=attempt,
                )
            except ProviderError as exc:
                last_error = exc
            except openai.APITimeoutError as exc:
                last_error = ProviderTimeout("provider timed out")
                last_error.__cause__ = exc
            except (
                openai.APIConnectionError,
                openai.RateLimitError,
                openai.InternalServerError,
            ) as exc:
                last_error = ProviderTransientError("provider transient error")
                last_error.__cause__ = exc
            except (ValueError, TypeError) as exc:
                last_error = ProviderSchemaError("provider output failed schema validation")
                last_error.__cause__ = exc
            if last_error is None or not last_error.retryable or attempt >= self.max_retries:
                break
        assert last_error is not None
        raise last_error


class DeterministicMode(StrEnum):
    VALID = "valid"
    REFUSAL = "refusal"
    CLARIFICATION = "clarification"
    MALFORMED = "malformed"
    SCHEMA_INVALID = "schema_invalid"
    UNSUPPORTED_CITATION = "unsupported_citation"
    PROVIDER_REFUSAL = "provider_refusal"
    TIMEOUT = "timeout"
    TRANSIENT_ERROR = "transient_error"
    INCOMPLETE = "incomplete"
    EXCESSIVE_TOKENS = "excessive_tokens"


class DeterministicProvider:
    def __init__(self, mode: DeterministicMode = DeterministicMode.VALID) -> None:
        self.mode = mode
        self.calls = 0

    def describe(self) -> ProviderDescription:
        return ProviderDescription(
            "deterministic-test", "p08-test-snapshot", ANSWER_SCHEMA_VERSION, False, False, "none"
        )

    def generate(
        self,
        question: str,
        intent: QueryIntent,
        evidence: EvidencePackage,
        conversation_context: tuple[str, ...] = (),
    ) -> ProviderResult:
        del question, conversation_context
        self.calls += 1
        controlled_retry = self.calls == 1
        if self.mode == DeterministicMode.TIMEOUT and controlled_retry:
            raise ProviderTimeout("controlled timeout")
        if self.mode == DeterministicMode.TRANSIENT_ERROR and controlled_retry:
            raise ProviderTransientError("controlled transient error")
        if self.mode == DeterministicMode.INCOMPLETE and controlled_retry:
            raise ProviderIncomplete("controlled incomplete response")
        if self.mode == DeterministicMode.PROVIDER_REFUSAL:
            raise ProviderRefusal("controlled provider refusal")
        if self.mode == DeterministicMode.MALFORMED and controlled_retry:
            raise ProviderMalformedOutput("controlled malformed output")
        if self.mode == DeterministicMode.SCHEMA_INVALID and controlled_retry:
            raise ProviderSchemaError("controlled schema-invalid output")
        if self.mode == DeterministicMode.REFUSAL:
            proposal = AnswerProposal(
                answer_state=AnswerState.REFUSAL,
                intent=intent,
                refusal_reason="The supplied evidence is insufficient.",
            )
        elif self.mode == DeterministicMode.CLARIFICATION:
            proposal = AnswerProposal(
                answer_state=AnswerState.CLARIFICATION,
                intent=intent,
                clarification_question="Which document or version should be used?",
            )
        else:
            if not evidence.items:
                raise ProviderSchemaError("valid deterministic output requires evidence")
            item = evidence.items[0]
            evidence_id = (
                "E999" if self.mode == DeterministicMode.UNSUPPORTED_CITATION else item.evidence_id
            )
            proposal = AnswerProposal.model_validate(
                {
                    "answer_state": "success",
                    "intent": intent,
                    "claims": [
                        {
                            "claim_id": "C1",
                            "text": item.evidence_text,
                            "claim_type": "fact",
                            "evidence": [
                                {"evidence_id": evidence_id, "exact_quote": item.evidence_text}
                            ],
                            "subquery_id": item.subquery_ids[0],
                        }
                    ],
                }
            )
        usage = UsageMetadata(
            100, 0, 50, 0, 50_000 if self.mode == DeterministicMode.EXCESSIVE_TOKENS else 150
        )
        return ProviderResult(
            proposal,
            "deterministic-response",
            "p08-test-snapshot",
            "completed",
            usage,
            1.0,
            0,
        )


class UnavailableProvider:
    def describe(self) -> ProviderDescription:
        return ProviderDescription(
            "unavailable", "none", ANSWER_SCHEMA_VERSION, False, False, "none"
        )

    def generate(
        self,
        question: str,
        intent: QueryIntent,
        evidence: EvidencePackage,
        conversation_context: tuple[str, ...] = (),
    ) -> ProviderResult:
        del question, intent, evidence, conversation_context
        raise ProviderUnavailable("generation provider is not configured")


def _has_refusal(output: object) -> bool:
    return "refusal" in str(output).casefold()


def _usage(value: object | None) -> UsageMetadata:
    if value is None:
        return UsageMetadata()
    input_details = getattr(value, "input_tokens_details", None)
    output_details = getattr(value, "output_tokens_details", None)
    return UsageMetadata(
        input_tokens=cast(int, getattr(value, "input_tokens", 0)),
        cached_input_tokens=cast(int, getattr(input_details, "cached_tokens", 0)),
        output_tokens=cast(int, getattr(value, "output_tokens", 0)),
        reasoning_tokens=cast(int, getattr(output_details, "reasoning_tokens", 0)),
        total_tokens=cast(int, getattr(value, "total_tokens", 0)),
    )
