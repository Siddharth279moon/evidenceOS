from __future__ import annotations

from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select

from evidenceos.config import Settings
from evidenceos.domain.enums import DocumentRole, RetrievalMethod
from evidenceos.indexing.embeddings import DeterministicEmbeddingProvider
from evidenceos.indexing.service import IndexingProcessor
from evidenceos.intake.services import IntakeService
from evidenceos.intake.storage import ObjectStorage
from evidenceos.persistence.models import DocumentVersion, RetrievalHit, RetrievalRun
from evidenceos.persistence.session import create_session_factory, unit_of_work
from evidenceos.reranking.provider import Reranker, RerankerDescription, RerankerTimeout
from evidenceos.retrieval.filters import PageRange, RetrievalFilters
from evidenceos.retrieval.service import RetrievalService
from evidenceos.security.errors import ResourceNotFound

from .test_p06_retrieval import seed

pytestmark = pytest.mark.integration


class TimedOutReranker:
    def describe(self) -> RerankerDescription:
        return RerankerDescription(
            "test", "test", "1", "1", "test", 512, 128, 64, 320, 8, 20, "logit", "test"
        )

    def score(self, query: str, candidates: object) -> object:
        del query, candidates
        raise RerankerTimeout("controlled timeout")


def test_four_configurations_filters_diagnostics_and_complete_fallback(
    p02_engine: Engine,
) -> None:
    factory = create_session_factory(p02_engine)
    principal, project, version, run = seed(factory, uuid4().hex, two_chunks=True)
    _, _, foreign_version, foreign_run = seed(factory, uuid4().hex)
    provider = DeterministicEmbeddingProvider()
    IndexingProcessor(factory, provider).process(run.id)
    IndexingProcessor(factory, provider).process(foreign_run.id)
    intake = IntakeService(Settings(), factory, cast(ObjectStorage, object()))
    with factory() as session:
        document_id = session.scalar(
            select(DocumentVersion.document_id).where(DocumentVersion.id == version.id)
        )
    assert isinstance(document_id, UUID)
    filters = RetrievalFilters(
        document_ids=[document_id],
        document_version_ids=[version.id],
        document_roles=[DocumentRole.PROJECT_SPECIFICATION],
        page_range=PageRange(start=1, end=1),
        section_path=["Operating limits"],
        extraction_methods=["native"],
        quality_states=["high"],
        language="en",
    )
    service = RetrievalService(factory, intake, provider)
    for method in (RetrievalMethod.LEXICAL, RetrievalMethod.DENSE, RetrievalMethod.FUSED):
        result = service.search(principal, project.id, "pressure", method, 5, "p07", filters)
        assert [hit.document_version_id for hit in result.hits] == [version.id]
        assert result.filters == filters.canonical()
        assert result.configuration["filter_hash"] == filters.digest()
    fused = service.search(
        principal, project.id, "pressure", RetrievalMethod.FUSED, 5, "p07", filters
    )
    fallback = RetrievalService(
        factory, intake, provider, cast(Reranker, TimedOutReranker())
    ).search(
        principal,
        project.id,
        "pressure",
        RetrievalMethod.FUSED_RERANKED,
        5,
        "p07",
        filters,
    )
    assert [hit.chunk_id for hit in fallback.hits] == [hit.chunk_id for hit in fused.hits]
    assert fallback.fallback_used and fallback.fallback_category == "timeout"
    with unit_of_work(factory) as session:
        persisted = session.get(RetrievalRun, fallback.retrieval_run_id)
        assert persisted is not None and persisted.query_text is None
        assert persisted.filter_hash == filters.digest() and persisted.fallback_used
        hit = session.scalar(
            select(RetrievalHit).where(RetrievalHit.retrieval_run_id == fallback.retrieval_run_id)
        )
        assert hit is not None and hit.fused_score is not None
        assert hit.lexical_component_rank is not None
    with pytest.raises(ResourceNotFound):
        service.search(
            principal,
            project.id,
            "pressure",
            RetrievalMethod.DENSE,
            5,
            "p07",
            RetrievalFilters(document_version_ids=[version.id, foreign_version.id]),
        )


def test_filter_sql_contains_tenant_and_filter_predicates() -> None:
    organization_id, project_id, document_id = uuid4(), uuid4(), uuid4()
    statement = RetrievalService._apply_filters(
        RetrievalService._base_query(organization_id, project_id),
        RetrievalFilters(document_ids=[document_id], page_numbers=[7], language="en"),
    ).limit(10)
    sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
    assert "chunks.organization_id" in sql and "chunks.project_id" in sql
    assert "documents.id IN" in sql and "chunks.page_number IN" in sql
    assert sql.index("documents.id IN") < sql.index("LIMIT 10")
