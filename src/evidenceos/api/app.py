from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.answering.provider import (
    GenerationProvider,
    OpenAIResponsesProvider,
    UnavailableProvider,
)
from evidenceos.answering.service import AnswerIdempotencyConflict, AnsweringService
from evidenceos.api.answering import build_answering_router
from evidenceos.api.deletion import build_deletion_router
from evidenceos.api.extraction import build_extraction_router
from evidenceos.api.health import (
    LiveResponse,
    ReadinessChecker,
    ReadyResponse,
    SystemReadinessChecker,
)
from evidenceos.api.intake import IntakeServices, build_intake_router
from evidenceos.api.requirements import build_requirements_router
from evidenceos.api.retrieval import build_retrieval_router
from evidenceos.api.security import (
    SecurityServices,
    build_principal_dependency,
    build_security_router,
    request_id,
)
from evidenceos.config import Settings, get_settings
from evidenceos.extraction.queries import ExtractionQueryService
from evidenceos.indexing.embeddings import EmbeddingProvider, LazyBGEEmbeddingProvider
from evidenceos.indexing.service import IndexingService
from evidenceos.intake.services import IdempotencyConflict, IntakeService, InvalidIntakeState
from evidenceos.intake.storage import ObjectStorage, ObjectStorageError, S3ObjectStorage
from evidenceos.intake.validation import UploadValidationError
from evidenceos.observability import (
    REQUEST_LATENCY,
    REQUESTS,
    event,
    metrics,
    parent_context,
    pool,
    reset_request_id,
    set_request_id,
    setup_telemetry,
    span,
)
from evidenceos.persistence.session import create_database_engine, create_session_factory
from evidenceos.requirements.service import RequirementService
from evidenceos.reranking.provider import HttpRerankerClient, Reranker
from evidenceos.retrieval.filters import InvalidRetrievalFilter
from evidenceos.retrieval.service import RetrievalService
from evidenceos.security.clock import Clock
from evidenceos.security.deletion import DeletionService
from evidenceos.security.errors import (
    LastOwnerViolation,
    PermissionDenied,
    RegistrationConflict,
    RegistrationDisabled,
    ResourceNotFound,
    SecurityServiceError,
)
from evidenceos.security.passwords import CredentialInputError
from evidenceos.security.services import AuthenticationService, TenancyService


def create_app(
    settings: Settings | None = None,
    readiness_checker: ReadinessChecker | None = None,
    session_factory: sessionmaker[Session] | None = None,
    clock: Clock | None = None,
    object_storage: ObjectStorage | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    reranker: Reranker | None = None,
    generation_provider: GenerationProvider | None = None,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    checker = readiness_checker or SystemReadinessChecker(resolved_settings)
    application = FastAPI(title="EvidenceOS", version="0.1.0")
    setup_telemetry(
        "evidenceos-api",
        str(resolved_settings.otlp_http_endpoint) if resolved_settings.otlp_http_endpoint else None,
    )
    factory = session_factory or create_session_factory(
        create_database_engine(resolved_settings.postgres_dsn.get_secret_value())
    )

    @application.middleware("http")
    async def observe_request(
        request: Request, call_next: Callable[..., Awaitable[Response]]
    ) -> Response:
        if request.url.path == "/metrics":
            return await call_next(request)
        started = time.perf_counter()
        correlation = str(uuid4())
        token = set_request_id(correlation)
        context = parent_context(request.headers.get("traceparent"))
        code = 500
        try:
            with span("evidenceos.http", parent=context):
                try:
                    response = await call_next(request)
                    code = response.status_code
                    return response
                finally:
                    route = request.scope.get("route")
                    path = route.path if route is not None else "unmatched"
                    method = (
                        request.method
                        if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE"}
                        else "OTHER"
                    )
                    REQUESTS.labels(path, method, str(code)).inc()
                    REQUEST_LATENCY.labels(path, method).observe(time.perf_counter() - started)
                    pool(factory.kw["bind"], "api")
                    event("http_request", status=f"s{code}")
        finally:
            reset_request_id(token)

    @application.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> Response:
        body, content_type = metrics()
        return Response(content=body, media_type=content_type)

    services = SecurityServices(
        settings=resolved_settings,
        authentication=AuthenticationService(resolved_settings, factory, clock),
        tenancy=TenancyService(factory),
    )
    storage = object_storage or S3ObjectStorage(resolved_settings)
    intake_services = IntakeServices(IntakeService(resolved_settings, factory, storage))
    deletion_service = DeletionService(resolved_settings, factory, storage, intake_services.intake)

    error_responses: dict[type[SecurityServiceError], tuple[int, str]] = {
        RegistrationDisabled: (status.HTTP_403_FORBIDDEN, "registration unavailable"),
        RegistrationConflict: (status.HTTP_409_CONFLICT, "registration could not be completed"),
        ResourceNotFound: (status.HTTP_404_NOT_FOUND, "resource not found"),
        PermissionDenied: (status.HTTP_403_FORBIDDEN, "permission denied"),
        LastOwnerViolation: (status.HTTP_409_CONFLICT, "an active owner is required"),
    }

    def security_error_handler(
        response_status: int, response_detail: str
    ) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
        async def handle_security_error(request: Request, exc: Exception) -> JSONResponse:
            del request, exc
            return JSONResponse(status_code=response_status, content={"detail": response_detail})

        return handle_security_error

    for exception_type, (status_code, detail) in error_responses.items():
        application.add_exception_handler(
            exception_type, security_error_handler(status_code, detail)
        )

    @application.exception_handler(CredentialInputError)
    async def credential_input_error(request: Request, exc: CredentialInputError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": str(exc)},
        )

    @application.exception_handler(IntegrityError)
    async def integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        del request, exc
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "operation conflicts with existing state"},
        )

    @application.exception_handler(UploadValidationError)
    async def upload_validation_error(request: Request, exc: UploadValidationError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"detail": str(exc)}
        )

    @application.exception_handler(IdempotencyConflict)
    async def idempotency_conflict(request: Request, exc: IdempotencyConflict) -> JSONResponse:
        del request
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @application.exception_handler(AnswerIdempotencyConflict)
    async def answer_idempotency_conflict(
        request: Request, exc: AnswerIdempotencyConflict
    ) -> JSONResponse:
        del request
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @application.exception_handler(InvalidIntakeState)
    async def invalid_intake_state(request: Request, exc: InvalidIntakeState) -> JSONResponse:
        del request
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @application.exception_handler(ObjectStorageError)
    async def object_storage_error(request: Request, exc: ObjectStorageError) -> JSONResponse:
        del request, exc
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "object storage unavailable"},
        )

    @application.exception_handler(InvalidRetrievalFilter)
    async def invalid_retrieval_filter(
        request: Request, exc: InvalidRetrievalFilter
    ) -> JSONResponse:
        del request
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @application.get("/health/live", response_model=LiveResponse, tags=["health"])
    async def live() -> LiveResponse:
        return LiveResponse()

    @application.get(
        "/health/ready",
        response_model=ReadyResponse,
        responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadyResponse}},
        tags=["health"],
    )
    async def ready() -> ReadyResponse | JSONResponse:
        dependencies = await checker.check()
        is_ready = all(item.status == "available" for item in dependencies)
        payload = ReadyResponse(
            status="ready" if is_ready else "not_ready",
            dependencies=dependencies,
        )
        if not is_ready:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content=payload.model_dump(mode="json"),
            )
        return payload

    application.include_router(build_security_router(services))
    application.include_router(
        build_deletion_router(deletion_service, build_principal_dependency(services), request_id)
    )
    application.include_router(
        build_intake_router(
            intake_services,
            build_principal_dependency(services),
            request_id,
        )
    )
    retrieval_service = RetrievalService(
        factory,
        intake_services.intake,
        embedding_provider or LazyBGEEmbeddingProvider(resolved_settings.embedding_model_path),
        reranker
        or HttpRerankerClient(
            str(resolved_settings.reranker_url),
            timeout_seconds=resolved_settings.reranker_timeout_seconds,
            candidate_limit=resolved_settings.reranker_candidate_limit,
        ),
        reranker_candidate_limit=resolved_settings.reranker_candidate_limit,
        reranker_timeout_seconds=resolved_settings.reranker_timeout_seconds,
        query_max_chars=resolved_settings.retrieval_query_max_chars,
        top_k_max=resolved_settings.retrieval_top_k_max,
    )
    application.include_router(
        build_retrieval_router(
            retrieval_service,
            IndexingService(factory, intake_services.intake),
            build_principal_dependency(services),
            request_id,
        )
    )
    selected_provider = generation_provider
    if (
        selected_provider is None
        and resolved_settings.generation_provider == "openai"
        and resolved_settings.openai_api_key is not None
    ):
        selected_provider = OpenAIResponsesProvider(
            resolved_settings.openai_api_key.get_secret_value(),
            model_snapshot=resolved_settings.generation_model,
            timeout_seconds=resolved_settings.generation_timeout_seconds,
            max_output_tokens=resolved_settings.generation_max_output_tokens,
            max_retries=0,
        )
    selected_provider = selected_provider or UnavailableProvider()
    application.include_router(
        build_answering_router(
            AnsweringService(
                resolved_settings,
                factory,
                intake_services.intake,
                retrieval_service,
                selected_provider,
            ),
            build_principal_dependency(services),
            request_id,
        )
    )
    application.include_router(
        build_extraction_router(
            ExtractionQueryService(factory, intake_services.intake),
            build_principal_dependency(services),
            request_id,
        )
    )
    application.include_router(
        build_requirements_router(RequirementService(factory), build_principal_dependency(services))
    )

    return application


app = create_app()
