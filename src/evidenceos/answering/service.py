from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.answering.decomposition import decompose_query
from evidenceos.answering.evidence import (
    SubqueryResult,
    build_evidence_package,
    safe_ref,
)
from evidenceos.answering.intent import classify_intent
from evidenceos.answering.prompts import (
    ANSWER_SCHEMA_VERSION,
    SYSTEM_INSTRUCTIONS,
    SYSTEM_PROMPT_VERSION,
)
from evidenceos.answering.provider import (
    GenerationProvider,
    ProviderError,
    ProviderRefusal,
    ProviderResult,
    UsageMetadata,
)
from evidenceos.answering.schemas import (
    AnswerProposal,
    AnswerResponse,
    CitationContextResponse,
    CitationResponse,
    ClaimResponse,
    ConversationResponse,
    EvidenceBudgets,
    EvidencePackage,
    MessagePage,
    MessageResponse,
    QuestionSubmission,
    TokenUsageResponse,
    ValidationResult,
)
from evidenceos.answering.sufficiency import assess_sufficiency
from evidenceos.answering.validation import (
    VALIDATOR_VERSION,
    EvidenceAuthority,
    render_answer,
    validate_answer,
)
from evidenceos.config import Settings
from evidenceos.domain.enums import (
    AnswerState,
    AuditOutcome,
    MessageRole,
    RetrievalMethod,
    SecurityAction,
)
from evidenceos.intake.services import IntakeService
from evidenceos.observability import (
    ANSWER_OUTCOMES,
    PROVIDER_TOKENS,
    VALIDATION_OUTCOMES,
    event,
    measured,
    timed,
)
from evidenceos.persistence.intake_repositories import IntakeRepository
from evidenceos.persistence.models import (
    Answer,
    AnswerClaim,
    AnswerRequest,
    AnswerValidationResult,
    Chunk,
    Citation,
    ClaimCitation,
    Conversation,
    EvidencePackageItem,
    EvidencePackageRecord,
    Message,
    ModelInvocation,
    QueryPlanRecord,
    QuerySubquery,
    RetrievalHit,
    RetrievalRun,
)
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import unit_of_work
from evidenceos.retrieval.filters import RetrievalFilters
from evidenceos.retrieval.service import RetrievalLink, RetrievalService, SearchHit
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import ResourceNotFound
from evidenceos.security.policy import Permission


class AnswerIdempotencyConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class _PackageState:
    package: EvidencePackage
    authorities: dict[str, EvidenceAuthority]
    record_items: dict[str, EvidencePackageItem]


class AnsweringService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        intake: IntakeService,
        retrieval: RetrievalService,
        provider: GenerationProvider,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.intake = intake
        self.retrieval = retrieval
        self.provider = provider
        self.budgets = EvidenceBudgets(
            query_tokens=settings.generation_query_max_tokens,
            conversation_tokens=settings.generation_conversation_max_tokens,
            total_evidence_tokens=settings.generation_evidence_max_tokens,
            item_tokens=settings.generation_evidence_item_max_tokens,
            item_count=settings.generation_evidence_item_max_count,
            per_subquery=settings.generation_evidence_per_subquery,
            generation_tokens=settings.generation_max_output_tokens,
            reserved_schema_tokens=settings.generation_reserved_schema_tokens,
        )

    def create_conversation(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        title: str | None,
        request_id: str,
    ) -> ConversationResponse:
        with unit_of_work(self.factory) as session:
            project, _ = self.intake._authorize(
                IntakeRepository(session),
                principal,
                project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            conversation = Conversation(
                organization_id=project.organization_id,
                project_id=project.id,
                created_by_user_id=principal.user_id,
                title=title.strip() if title else None,
            )
            session.add(conversation)
            session.flush()
            self._audit(
                session, principal, conversation, request_id, SecurityAction.CREATE_CONVERSATION
            )
            return ConversationResponse.model_validate(conversation)

    def get_conversation(
        self, principal: AuthenticatedPrincipal, conversation_id: UUID, request_id: str
    ) -> ConversationResponse:
        with self.factory() as session:
            conversation = self._authorized_conversation(
                session, principal, conversation_id, request_id
            )
            return ConversationResponse.model_validate(conversation)

    def list_messages(
        self,
        principal: AuthenticatedPrincipal,
        conversation_id: UUID,
        request_id: str,
        *,
        offset: int,
        limit: int,
    ) -> MessagePage:
        with self.factory() as session:
            conversation = self._authorized_conversation(
                session, principal, conversation_id, request_id
            )
            rows = list(
                session.scalars(
                    select(Message)
                    .where(
                        Message.organization_id == conversation.organization_id,
                        Message.project_id == conversation.project_id,
                        Message.conversation_id == conversation.id,
                    )
                    .order_by(Message.created_at, Message.id)
                    .offset(offset)
                    .limit(limit + 1)
                )
            )
            return MessagePage(
                items=tuple(MessageResponse.model_validate(row) for row in rows[:limit]),
                offset=offset,
                limit=limit,
                has_more=len(rows) > limit,
            )

    @measured("query")
    def submit(
        self,
        principal: AuthenticatedPrincipal,
        conversation_id: UUID,
        body: QuestionSubmission,
        idempotency_key: str,
        request_id: str,
    ) -> AnswerResponse:
        started = time.perf_counter()
        key = idempotency_key.strip()
        if not key or len(key) > 200:
            raise ValueError("a bounded Idempotency-Key is required")
        fingerprint = self._fingerprint(body)
        existing = self._find_existing(principal, conversation_id, key, fingerprint, request_id)
        if existing is not None:
            return existing
        request, conversation = self._create_request(
            principal, conversation_id, body, key, fingerprint, request_id
        )
        classification = classify_intent(
            body.question, has_conversation_context=body.reply_to_message_id is not None
        )
        plan = decompose_query(
            body.question,
            classification.intent,
            body.filters or self._empty_filters(),
            maximum_evidence_items=self.budgets.per_subquery,
        )
        subquery_ids = self._persist_plan(request, classification, plan)
        if classification.clarification_required:
            proposal = AnswerProposal(
                answer_state=AnswerState.CLARIFICATION,
                intent=classification.intent,
                clarification_question=(
                    "Please clarify the document, version, or subject of the question."
                ),
            )
            return self._persist_answer(
                request,
                conversation,
                body,
                proposal,
                ValidationResult(
                    valid=True, decisions=("clarification required before retrieval",)
                ),
                None,
                None,
                subquery_ids,
                started,
                refusal_code="AMBIGUOUS_QUERY",
            )

        results: list[SubqueryResult] = []
        for subquery in plan.subqueries:
            result = self.retrieval.search(
                principal,
                conversation.project_id,
                subquery.query,
                body.retrieval_configuration,
                min(10, self.settings.retrieval_top_k_max),
                request_id,
                subquery.inherited_filters,
                link=RetrievalLink(
                    request.user_message_id,
                    subquery_ids[subquery.subquery_id],
                    classification.intent,
                ),
            )
            results.append(SubqueryResult(subquery.subquery_id, result))
        package_state = self._persist_package(request, tuple(results))
        sufficient = assess_sufficiency(classification.intent, package_state.package)
        if not sufficient.sufficient:
            proposal = AnswerProposal(
                answer_state=AnswerState.REFUSAL,
                intent=classification.intent,
                refusal_reason="The authorized evidence is insufficient for a supported answer.",
                missing_information=sufficient.decisions,
            )
            return self._persist_answer(
                request,
                conversation,
                body,
                proposal,
                ValidationResult(valid=True, decisions=sufficient.decisions),
                package_state,
                None,
                subquery_ids,
                started,
                refusal_code=sufficient.reason_code,
            )

        provider_result: ProviderResult | None = None
        provider_error: ProviderError | None = None
        retry_count = 0
        context = self._bounded_context(conversation.id, request.user_message_id)
        while True:
            try:
                provider_result = timed(
                    "provider",
                    self.provider.generate,
                    body.question,
                    classification.intent,
                    package_state.package,
                    context,
                )
                PROVIDER_TOKENS.labels("input").inc(provider_result.usage.input_tokens)
                PROVIDER_TOKENS.labels("output").inc(provider_result.usage.output_tokens)
                break
            except ProviderError as exc:
                provider_error = exc
                if not exc.retryable or retry_count >= self.settings.generation_max_retries:
                    break
                retry_count += 1
        if provider_error is not None and provider_result is None:
            event("provider_outcome", status="error", category=provider_error.category)
            refusal = isinstance(provider_error, ProviderRefusal)
            proposal = AnswerProposal(
                answer_state=AnswerState.REFUSAL if refusal else AnswerState.FAILURE,
                intent=classification.intent,
                refusal_reason="The model provider declined the request." if refusal else None,
            )
            return self._persist_answer(
                request,
                conversation,
                body,
                proposal,
                ValidationResult(
                    valid=refusal, failure_codes=(() if refusal else ("PROVIDER_FAILURE",))
                ),
                package_state,
                None,
                subquery_ids,
                started,
                refusal_code="PROVIDER_REFUSAL" if refusal else "PROVIDER_FAILURE",
                provider_error=provider_error,
                retry_count=retry_count,
            )
        assert provider_result is not None
        usage_ceiling = (
            self.budgets.query_tokens
            + self.budgets.conversation_tokens
            + self.budgets.total_evidence_tokens
            + self.budgets.generation_tokens
            + self.budgets.reserved_schema_tokens
        )
        if (
            provider_result.usage.output_tokens > self.settings.generation_max_output_tokens
            or provider_result.usage.total_tokens > usage_ceiling
        ):
            proposal = AnswerProposal(
                answer_state=AnswerState.FAILURE, intent=classification.intent
            )
            return self._persist_answer(
                request,
                conversation,
                body,
                proposal,
                ValidationResult(valid=False, failure_codes=("EXCESSIVE_OUTPUT_TOKENS",)),
                package_state,
                provider_result,
                subquery_ids,
                started,
                refusal_code="PROVIDER_FAILURE",
                retry_count=retry_count,
            )
        validation = timed(
            "validation",
            validate_answer,
            provider_result.proposal,
            package_state.package,
            package_state.authorities,
            expected_intent=classification.intent,
            organization_id=request.organization_id,
            project_id=request.project_id,
        )
        proposal = provider_result.proposal
        refusal_code = None
        if not validation.valid:
            proposal = AnswerProposal(
                answer_state=AnswerState.REFUSAL,
                intent=classification.intent,
                refusal_reason="The proposed answer could not be verified against exact evidence.",
            )
            refusal_code = "CITATION_VALIDATION_FAILED"
        return self._persist_answer(
            request,
            conversation,
            body,
            proposal,
            validation,
            package_state,
            provider_result,
            subquery_ids,
            started,
            refusal_code=refusal_code,
            retry_count=retry_count + provider_result.retry_count,
        )

    def get_answer(
        self, principal: AuthenticatedPrincipal, answer_id: UUID, request_id: str
    ) -> AnswerResponse:
        with self.factory() as session:
            answer = session.get(Answer, answer_id)
            if answer is None:
                raise ResourceNotFound
            self.intake._authorize(
                IntakeRepository(session),
                principal,
                answer.project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            return self._response(session, answer)

    def citation_context(
        self, principal: AuthenticatedPrincipal, citation_id: UUID, request_id: str
    ) -> CitationContextResponse:
        with unit_of_work(self.factory) as session:
            citation = session.get(Citation, citation_id)
            if citation is None:
                raise ResourceNotFound
            self.intake._authorize(
                IntakeRepository(session),
                principal,
                citation.project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
            chunk = session.get(Chunk, citation.chunk_id) if citation.chunk_id else None
            if chunk is None or chunk.document_version_id != citation.document_version_id:
                raise ResourceNotFound
            before = chunk.evidence_text[max(0, citation.char_start - 300) : citation.char_start]
            after = chunk.evidence_text[citation.char_end : citation.char_end + 300]
            self._audit_citation(session, principal, citation, request_id)
            return CitationContextResponse(
                citation_id=citation.id,
                document_version_id=citation.document_version_id,
                quote=citation.quote,
                context_before=before,
                context_after=after,
                page_number=chunk.page_number,
                structural_path=chunk.structural_path,
                section_path=tuple(chunk.section_path_json),
            )

    def _find_existing(
        self,
        principal: AuthenticatedPrincipal,
        conversation_id: UUID,
        key: str,
        fingerprint: str,
        request_id: str,
    ) -> AnswerResponse | None:
        with self.factory() as session:
            conversation = self._authorized_conversation(
                session, principal, conversation_id, request_id
            )
            request = session.scalar(
                select(AnswerRequest).where(
                    AnswerRequest.created_by_user_id == principal.user_id,
                    AnswerRequest.organization_id == conversation.organization_id,
                    AnswerRequest.project_id == conversation.project_id,
                    AnswerRequest.conversation_id == conversation.id,
                    AnswerRequest.operation == "answer",
                    AnswerRequest.idempotency_key == key,
                )
            )
            if request is None:
                return None
            if request.request_fingerprint != fingerprint:
                raise AnswerIdempotencyConflict("idempotency key was used for another request")
            answer = session.scalar(select(Answer).where(Answer.answer_request_id == request.id))
            if answer is None:
                raise AnswerIdempotencyConflict("the matching request is still in progress")
            return self._response(session, answer)

    @measured("authorization")
    def _create_request(
        self,
        principal: AuthenticatedPrincipal,
        conversation_id: UUID,
        body: QuestionSubmission,
        key: str,
        fingerprint: str,
        request_id: str,
    ) -> tuple[AnswerRequest, Conversation]:
        try:
            with unit_of_work(self.factory) as session:
                conversation = self._authorized_conversation(
                    session, principal, conversation_id, request_id
                )
                if body.reply_to_message_id is not None:
                    parent = session.scalar(
                        select(Message).where(
                            Message.id == body.reply_to_message_id,
                            Message.conversation_id == conversation.id,
                            Message.organization_id == conversation.organization_id,
                            Message.project_id == conversation.project_id,
                        )
                    )
                    if parent is None:
                        raise ResourceNotFound
                message = Message(
                    organization_id=conversation.organization_id,
                    project_id=conversation.project_id,
                    conversation_id=conversation.id,
                    role=MessageRole.USER,
                    content=body.question,
                    reply_to_message_id=body.reply_to_message_id,
                )
                session.add(message)
                session.flush()
                request = AnswerRequest(
                    organization_id=conversation.organization_id,
                    project_id=conversation.project_id,
                    conversation_id=conversation.id,
                    user_message_id=message.id,
                    created_by_user_id=principal.user_id,
                    request_fingerprint=fingerprint,
                    idempotency_key=key,
                    state="in_progress",
                    prompt_policy_version=SYSTEM_PROMPT_VERSION,
                )
                session.add(request)
                session.flush()
                self._audit(
                    session, principal, conversation, request_id, SecurityAction.SUBMIT_QUESTION
                )
                return request, conversation
        except IntegrityError as exc:
            raise AnswerIdempotencyConflict("duplicate request is already being processed") from exc

    @measured("query_plan")
    def _persist_plan(
        self, request: AnswerRequest, classification: object, plan: object
    ) -> dict[str, UUID]:
        from evidenceos.answering.schemas import IntentClassification, QueryPlan

        result = classification
        query_plan = plan
        assert isinstance(result, IntentClassification) and isinstance(query_plan, QueryPlan)
        with unit_of_work(self.factory) as session:
            record = QueryPlanRecord(
                organization_id=request.organization_id,
                project_id=request.project_id,
                answer_request_id=request.id,
                intent=result.intent,
                classifier_type=result.classifier_type,
                classifier_version=result.classifier_version,
                decision_reason=result.decision_reason,
                ambiguous=result.ambiguous,
                candidate_intents_json=[item.value for item in result.candidate_intents],
                clarification_required=result.clarification_required,
                parent_question_hash=hashlib.sha256(
                    query_plan.parent_question.encode()
                ).hexdigest(),
                inherited_filters_json=query_plan.subqueries[0].inherited_filters.canonical(),
            )
            session.add(record)
            session.flush()
            identifiers: dict[str, UUID] = {}
            for ordinal, item in enumerate(query_plan.subqueries, 1):
                subquery = QuerySubquery(
                    organization_id=request.organization_id,
                    project_id=request.project_id,
                    query_plan_id=record.id,
                    local_id=item.subquery_id,
                    ordinal=ordinal,
                    query_text=item.query,
                    purpose=item.purpose,
                    expected_evidence_role=item.expected_evidence_role,
                    required_coverage=item.required_coverage,
                    inherited_filters_json=item.inherited_filters.canonical(),
                    maximum_evidence_items=item.maximum_evidence_items,
                )
                session.add(subquery)
                session.flush()
                identifiers[item.subquery_id] = subquery.id
            return identifiers

    @measured("evidence_package")
    def _persist_package(
        self, request: AnswerRequest, results: tuple[SubqueryResult, ...]
    ) -> _PackageState:
        package = build_evidence_package(results, self.budgets)
        authorities: dict[str, EvidenceAuthority] = {}
        record_items: dict[str, EvidencePackageItem] = {}
        with unit_of_work(self.factory) as session:
            record = EvidencePackageRecord(
                organization_id=request.organization_id,
                project_id=request.project_id,
                answer_request_id=request.id,
                considered_count=package.considered_count,
                selected_count=package.selected_count,
                token_count=package.token_count,
                truncated_count=package.truncated_count,
                deduplicated_count=package.deduplicated_count,
                subquery_coverage_json=package.subquery_coverage,
                dropped_items_json=[item.model_dump(mode="json") for item in package.excluded],
            )
            session.add(record)
            session.flush()
            for ordinal, item in enumerate(package.items, 1):
                hit, run_id = self._resolve_hit(item, results)
                stored_hit = session.scalar(
                    select(RetrievalHit).where(
                        RetrievalHit.retrieval_run_id == run_id,
                        RetrievalHit.chunk_id == hit.chunk_id,
                        RetrievalHit.organization_id == request.organization_id,
                        RetrievalHit.project_id == request.project_id,
                    )
                )
                if stored_hit is None:
                    raise ResourceNotFound
                row = EvidencePackageItem(
                    organization_id=request.organization_id,
                    project_id=request.project_id,
                    evidence_package_id=record.id,
                    retrieval_hit_id=stored_hit.id,
                    chunk_id=hit.chunk_id,
                    evidence_id=item.evidence_id,
                    ordinal=ordinal,
                    token_count=item.token_count,
                    truncated=item.truncated,
                    subquery_ids_json=list(item.subquery_ids),
                )
                session.add(row)
                session.flush()
                record_items[item.evidence_id] = row
                authorities[item.evidence_id] = EvidenceAuthority(
                    item.evidence_id,
                    request.organization_id,
                    request.project_id,
                    hit.document_version_id,
                    hit.chunk_id,
                    stored_hit.id,
                    item.evidence_text,
                    item.context_prefix,
                    item.page_number,
                    item.structural_path,
                    item.section_path,
                )
        return _PackageState(package, authorities, record_items)

    @staticmethod
    def _resolve_hit(item: object, results: tuple[SubqueryResult, ...]) -> tuple[SearchHit, UUID]:
        from evidenceos.answering.schemas import EvidenceItem

        assert isinstance(item, EvidenceItem)
        matches = [
            (hit, result.result.retrieval_run_id)
            for result in results
            for hit in result.result.hits
            if safe_ref(hit.document_version_id) == item.version_ref
            and hit.evidence_text.startswith(item.evidence_text)
            and hit.page_number == item.page_number
            and hit.structural_path == item.structural_path
        ]
        if not matches:
            raise ResourceNotFound
        return matches[0]

    @measured("persistence")
    def _persist_answer(
        self,
        request: AnswerRequest,
        conversation: Conversation,
        body: QuestionSubmission,
        proposal: AnswerProposal,
        validation: ValidationResult,
        package_state: _PackageState | None,
        provider_result: ProviderResult | None,
        subquery_ids: dict[str, UUID],
        started: float,
        *,
        refusal_code: str | None,
        provider_error: ProviderError | None = None,
        retry_count: int = 0,
    ) -> AnswerResponse:
        rendered = render_answer(proposal, validation.citations)
        with unit_of_work(self.factory) as session:
            assistant = Message(
                organization_id=request.organization_id,
                project_id=request.project_id,
                conversation_id=conversation.id,
                role=MessageRole.ASSISTANT,
                content=rendered,
                reply_to_message_id=request.user_message_id,
            )
            session.add(assistant)
            session.flush()
            first_run = session.scalar(
                select(RetrievalRun)
                .where(RetrievalRun.message_id == request.user_message_id)
                .order_by(RetrievalRun.created_at)
            )
            description = self.provider.describe()
            answer = Answer(
                organization_id=request.organization_id,
                project_id=request.project_id,
                message_id=request.user_message_id,
                assistant_message_id=assistant.id,
                answer_request_id=request.id,
                retrieval_run_id=first_run.id if first_run else None,
                state=proposal.answer_state,
                content=rendered,
                model_name=provider_result.actual_model if provider_result else None,
                intent=proposal.intent,
                prompt_version=SYSTEM_PROMPT_VERSION,
                schema_version=ANSWER_SCHEMA_VERSION,
                missing_information_json=list(proposal.missing_information),
                uncertainties_json=list(proposal.uncertainties),
                clarification_question=proposal.clarification_question,
                refusal_reason=proposal.refusal_reason,
                refusal_code=refusal_code,
            )
            session.add(answer)
            session.flush()
            claims: dict[str, AnswerClaim] = {}
            for ordinal, claim in enumerate(proposal.claims, 1):
                row = AnswerClaim(
                    organization_id=request.organization_id,
                    project_id=request.project_id,
                    answer_id=answer.id,
                    query_subquery_id=subquery_ids.get(claim.subquery_id or ""),
                    local_claim_id=claim.claim_id,
                    ordinal=ordinal,
                    claim_text=claim.text,
                    claim_type=claim.claim_type,
                    comparison_side=claim.comparison_side,
                    uncertainty=claim.uncertainty,
                )
                session.add(row)
                session.flush()
                claims[claim.claim_id] = row
            for verified in validation.citations:
                source = package_state.authorities[verified.evidence_id] if package_state else None
                item = package_state.record_items[verified.evidence_id] if package_state else None
                chunk = session.get(Chunk, verified.chunk_id)
                if source is None or item is None or chunk is None:
                    raise ResourceNotFound
                citation = Citation(
                    organization_id=request.organization_id,
                    project_id=request.project_id,
                    answer_id=answer.id,
                    document_version_id=verified.document_version_id,
                    page_id=chunk.page_id,
                    page_number=chunk.page_number,
                    chunk_id=verified.chunk_id,
                    retrieval_hit_id=verified.retrieval_hit_id,
                    evidence_package_item_id=item.id,
                    structural_path=verified.structural_path,
                    section_path_json=list(verified.section_path),
                    ordinal=verified.ordinal,
                    quote=verified.quote,
                    char_start=verified.char_start,
                    char_end=verified.char_end,
                )
                session.add(citation)
                session.flush()
                session.add(
                    ClaimCitation(
                        organization_id=request.organization_id,
                        project_id=request.project_id,
                        answer_claim_id=claims[verified.claim_id].id,
                        citation_id=citation.id,
                    )
                )
            session.add(
                AnswerValidationResult(
                    organization_id=request.organization_id,
                    project_id=request.project_id,
                    answer_request_id=request.id,
                    answer_id=answer.id,
                    validator_version=VALIDATOR_VERSION,
                    valid=validation.valid,
                    failure_codes_json=list(validation.failure_codes),
                    decisions_json=list(validation.decisions),
                )
            )
            usage = provider_result.usage if provider_result else UsageMetadata()
            if provider_result is not None or provider_error is not None:
                session.add(
                    ModelInvocation(
                        organization_id=request.organization_id,
                        project_id=request.project_id,
                        answer_request_id=request.id,
                        purpose="grounded_answer",
                        provider=description.provider,
                        model_snapshot=description.model_snapshot,
                        prompt_version=SYSTEM_PROMPT_VERSION,
                        prompt_hash=hashlib.sha256(SYSTEM_INSTRUCTIONS.encode()).hexdigest(),
                        response_schema_version=ANSWER_SCHEMA_VERSION,
                        input_tokens=usage.input_tokens,
                        cached_input_tokens=usage.cached_input_tokens,
                        output_tokens=usage.output_tokens,
                        reasoning_tokens=usage.reasoning_tokens,
                        total_tokens=usage.total_tokens,
                        latency_ms=provider_result.latency_ms if provider_result else 0,
                        retry_count=min(retry_count, 1),
                        provider_status=provider_result.status if provider_result else "failed",
                        safe_error_category=provider_error.category if provider_error else None,
                        provider_response_id=provider_result.provider_response_id
                        if provider_result
                        else None,
                    )
                )
            stored_request = session.get(AnswerRequest, request.id)
            assert stored_request is not None
            stored_request.state = (
                "completed" if proposal.answer_state != AnswerState.FAILURE else "failed"
            )
            stored_request.safe_error_code = refusal_code
            session.flush()
            ANSWER_OUTCOMES.labels(proposal.answer_state.value).inc()
            VALIDATION_OUTCOMES.labels("valid" if validation.valid else "invalid").inc()
            return self._response(
                session, answer, latency_ms=(time.perf_counter() - started) * 1000
            )

    def _response(
        self, session: Session, answer: Answer, *, latency_ms: float | None = None
    ) -> AnswerResponse:
        request = (
            session.get(AnswerRequest, answer.answer_request_id)
            if answer.answer_request_id
            else None
        )
        if request is None or answer.assistant_message_id is None or answer.intent is None:
            raise ResourceNotFound
        invocation = session.scalar(
            select(ModelInvocation)
            .where(ModelInvocation.answer_request_id == request.id)
            .order_by(ModelInvocation.created_at.desc())
        )
        claim_rows = list(
            session.scalars(
                select(AnswerClaim)
                .where(AnswerClaim.answer_id == answer.id)
                .order_by(AnswerClaim.ordinal)
            )
        )
        citations = list(
            session.scalars(
                select(Citation).where(Citation.answer_id == answer.id).order_by(Citation.ordinal)
            )
        )
        raw_links = (
            list(
                session.execute(
                    select(ClaimCitation.answer_claim_id, ClaimCitation.citation_id).where(
                        ClaimCitation.citation_id.in_([row.id for row in citations])
                    )
                )
            )
            if citations
            else []
        )
        links = [(row[0], row[1]) for row in raw_links]
        claim_by_id = {row.id: row for row in claim_rows}
        citation_by_id = {row.id: row for row in citations}
        linked: dict[UUID, list[Citation]] = {row.id: [] for row in claim_rows}
        for claim_id, citation_id in links:
            if claim_id in claim_by_id and citation_id in citation_by_id:
                linked[claim_id].append(citation_by_id[citation_id])
        citation_responses = tuple(
            self._citation_response(row, claim_by_id, links) for row in citations
        )
        claim_responses = tuple(
            ClaimResponse(
                claim_id=row.local_claim_id,
                text=row.claim_text,
                claim_type=row.claim_type,
                subquery_id=self._subquery_local_id(session, row.query_subquery_id),
                comparison_side=row.comparison_side,
                uncertainty=row.uncertainty,
                citations=tuple(
                    self._citation_response(item, claim_by_id, links) for item in linked[row.id]
                ),
            )
            for row in claim_rows
        )
        usage = TokenUsageResponse(
            input_tokens=invocation.input_tokens if invocation else 0,
            cached_input_tokens=invocation.cached_input_tokens if invocation else 0,
            output_tokens=invocation.output_tokens if invocation else 0,
            reasoning_tokens=invocation.reasoning_tokens if invocation else 0,
            total_tokens=invocation.total_tokens if invocation else 0,
        )
        retrieval = (
            session.get(RetrievalRun, answer.retrieval_run_id) if answer.retrieval_run_id else None
        )
        return AnswerResponse(
            answer_id=answer.id,
            conversation_id=request.conversation_id,
            user_message_id=request.user_message_id,
            assistant_message_id=answer.assistant_message_id,
            state=answer.state,
            rendered_answer=answer.content,
            claims=claim_responses,
            citations=citation_responses,
            missing_information=tuple(answer.missing_information_json),
            uncertainties=tuple(answer.uncertainties_json),
            clarification_question=answer.clarification_question,
            refusal_reason=answer.refusal_reason,
            refusal_code=answer.refusal_code,
            intent=answer.intent,
            retrieval_configuration=retrieval.method if retrieval else body_default_method(),
            prompt_version=answer.prompt_version or SYSTEM_PROMPT_VERSION,
            model_snapshot=answer.model_name,
            token_usage=usage,
            latency_ms=latency_ms
            if latency_ms is not None
            else (invocation.latency_ms if invocation else 0),
            retry_count=invocation.retry_count if invocation else 0,
            fallback_used=retrieval.fallback_used if retrieval else False,
        )

    @staticmethod
    def _citation_response(
        citation: Citation,
        claims: dict[UUID, AnswerClaim],
        links: list[tuple[UUID, UUID]],
    ) -> CitationResponse:
        claim_id = next((left for left, right in links if right == citation.id), None)
        claim = claims.get(claim_id) if claim_id else None
        return CitationResponse(
            citation_id=citation.id,
            ordinal=citation.ordinal,
            claim_id=claim.local_claim_id if claim else "unknown",
            exact_quote=citation.quote,
            version_ref=safe_ref(citation.document_version_id),
            page_number=citation.page_number,
            structural_path=citation.structural_path,
            section_path=tuple(citation.section_path_json),
            context_url=f"/citations/{citation.id}/context",
        )

    @staticmethod
    def _subquery_local_id(session: Session, identifier: UUID | None) -> str | None:
        row = session.get(QuerySubquery, identifier) if identifier else None
        return row.local_id if row else None

    def _authorized_conversation(
        self,
        session: Session,
        principal: AuthenticatedPrincipal,
        conversation_id: UUID,
        request_id: str,
    ) -> Conversation:
        conversation = session.get(Conversation, conversation_id)
        if conversation is None:
            raise ResourceNotFound
        self.intake._authorize(
            IntakeRepository(session),
            principal,
            conversation.project_id,
            Permission.READ_PROJECT_CONTENT,
            request_id=request_id,
        )
        return conversation

    def _bounded_context(self, conversation_id: UUID, current_message_id: UUID) -> tuple[str, ...]:
        with self.factory() as session:
            rows = list(
                session.scalars(
                    select(Message)
                    .where(
                        Message.conversation_id == conversation_id,
                        Message.id != current_message_id,
                    )
                    .order_by(Message.created_at.desc())
                    .limit(20)
                )
            )
        budget_chars = self.budgets.conversation_tokens * 3
        selected: list[str] = []
        used = 0
        for row in rows:
            value = f"{row.role.value}: {row.content}"
            if used + len(value) > budget_chars:
                continue
            selected.append(value)
            used += len(value)
        return tuple(reversed(selected))

    @staticmethod
    def _fingerprint(body: QuestionSubmission) -> str:
        encoded = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()

    @staticmethod
    def _empty_filters() -> RetrievalFilters:
        return RetrievalFilters()

    @staticmethod
    def _audit(
        session: Session,
        principal: AuthenticatedPrincipal,
        conversation: Conversation,
        request_id: str,
        action: SecurityAction,
    ) -> None:
        SecurityRepository(session).append_audit(
            action=action,
            outcome=AuditOutcome.SUCCESS,
            reason_code="AUTHORIZED",
            request_id=request_id,
            resource_type="conversation",
            actor_user_id=principal.user_id,
            organization_id=conversation.organization_id,
            project_id=conversation.project_id,
            resource_id=conversation.id,
        )

    @staticmethod
    def _audit_citation(
        session: Session, principal: AuthenticatedPrincipal, citation: Citation, request_id: str
    ) -> None:
        SecurityRepository(session).append_audit(
            action=SecurityAction.VIEW_CITATION,
            outcome=AuditOutcome.SUCCESS,
            reason_code="AUTHORIZED",
            request_id=request_id,
            resource_type="citation",
            actor_user_id=principal.user_id,
            organization_id=citation.organization_id,
            project_id=citation.project_id,
            resource_id=citation.id,
        )


def body_default_method() -> RetrievalMethod:
    return RetrievalMethod.DENSE
