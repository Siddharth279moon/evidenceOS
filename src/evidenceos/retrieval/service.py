from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Select, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.domain.enums import DocumentRole, QueryIntent, RetrievalMethod, RunStatus
from evidenceos.indexing.embeddings import EmbeddingProvider
from evidenceos.intake.services import IntakeService, InvalidIntakeState
from evidenceos.observability import RETRIEVAL_HITS, event, measured, timed
from evidenceos.persistence.intake_repositories import IntakeRepository
from evidenceos.persistence.models import (
    Chunk,
    Document,
    DocumentVersion,
    ExtractionRun,
    IndexingRun,
    RetrievalHit,
    RetrievalRun,
)
from evidenceos.persistence.session import unit_of_work
from evidenceos.reranking.provider import RerankCandidate, Reranker, RerankerError
from evidenceos.retrieval.filters import InvalidRetrievalFilter, RetrievalFilters
from evidenceos.retrieval.fusion import RRFConfig, reciprocal_rank_fusion
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import ResourceNotFound
from evidenceos.security.policy import Permission


@dataclass(frozen=True)
class SearchHit:
    rank: int
    chunk_id: UUID
    document_id: UUID
    document_version_id: UUID
    document_role: str
    evidence_text: str
    context_prefix: str | None
    page_number: int | None
    structural_path: str | None
    section_path: tuple[str, ...]
    extraction_method: str
    quality_state: str
    language: str
    score: float
    lexical_rank: float | None = None
    cosine_distance: float | None = None
    cosine_similarity: float | None = None
    lexical_component_rank: int | None = None
    dense_component_rank: int | None = None
    lexical_rrf_contribution: float | None = None
    dense_rrf_contribution: float | None = None
    fused_score: float | None = None
    fused_rank: int | None = None
    reranker_score: float | None = None
    reranker_rank: int | None = None
    reranker_truncated: bool = False
    indexing_run_id: UUID | None = None


@dataclass(frozen=True)
class SearchResult:
    retrieval_run_id: UUID
    method: RetrievalMethod
    hits: tuple[SearchHit, ...]
    total_latency_ms: float
    query_embedding_latency_ms: float | None
    lexical_latency_ms: float | None
    dense_search_latency_ms: float | None
    fusion_latency_ms: float | None
    reranker_latency_ms: float | None
    fallback_used: bool
    fallback_category: str | None
    filters: dict[str, object]
    configuration: dict[str, object]


@dataclass(frozen=True)
class RetrievalLink:
    message_id: UUID
    query_subquery_id: UUID
    intent: QueryIntent


class RetrievalService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        intake: IntakeService,
        provider: EmbeddingProvider,
        reranker: Reranker | None = None,
        *,
        rrf: RRFConfig | None = None,
        reranker_candidate_limit: int = 20,
        reranker_timeout_seconds: float = 2.0,
        query_max_chars: int = 2000,
        top_k_max: int = 50,
    ) -> None:
        self.factory, self.intake, self.provider = factory, intake, provider
        self.reranker = reranker
        self.rrf = rrf or RRFConfig()
        if not 1 <= reranker_candidate_limit <= 50:
            raise ValueError("reranker candidate limit must be between 1 and 50")
        self.reranker_candidate_limit = reranker_candidate_limit
        self.reranker_timeout_seconds = reranker_timeout_seconds
        self.query_max_chars = query_max_chars
        self.top_k_max = top_k_max

    def search(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        query: str,
        method: RetrievalMethod,
        top_k: int,
        request_id: str,
        filters: RetrievalFilters | None = None,
        *,
        approximate: bool = False,
        link: RetrievalLink | None = None,
    ) -> SearchResult:
        if method == RetrievalMethod.LEXICAL:
            return self.lexical(
                principal, project_id, query, top_k, request_id, filters=filters, link=link
            )
        if method == RetrievalMethod.DENSE:
            return self.dense(
                principal,
                project_id,
                query,
                top_k,
                request_id,
                filters=filters,
                approximate=approximate,
                link=link,
            )
        if method in {RetrievalMethod.FUSED, RetrievalMethod.FUSED_RERANKED}:
            return self._fused(
                principal,
                project_id,
                query,
                top_k,
                request_id,
                filters or RetrievalFilters(),
                rerank=method == RetrievalMethod.FUSED_RERANKED,
                approximate=approximate,
                link=link,
            )
        raise ValueError("unsupported retrieval configuration")

    def lexical(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        query: str,
        top_k: int,
        request_id: str,
        allowed_versions: list[UUID] | None = None,
        *,
        filters: RetrievalFilters | None = None,
        link: RetrievalLink | None = None,
    ) -> SearchResult:
        selected = self._compat_filters(allowed_versions, filters)
        organization_id = self._authorize(principal, project_id, request_id, selected)
        query = self._validate(query, top_k)
        started = time.perf_counter()
        with unit_of_work(self.factory) as session:
            hits = self._lexical_candidates(
                session, organization_id, project_id, query, top_k, selected
            )
            lexical_ms = (time.perf_counter() - started) * 1000
            return self._persist(
                session,
                organization_id,
                project_id,
                hits,
                RetrievalMethod.LEXICAL,
                query,
                top_k,
                started,
                None,
                lexical_ms,
                None,
                None,
                None,
                False,
                None,
                selected,
                {"text_search_config": "english", "ranking": "ts_rank_cd", "normalization": 32},
                link,
            )

    def dense(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        query: str,
        top_k: int,
        request_id: str,
        allowed_versions: list[UUID] | None = None,
        *,
        filters: RetrievalFilters | None = None,
        approximate: bool = False,
        link: RetrievalLink | None = None,
    ) -> SearchResult:
        selected = self._compat_filters(allowed_versions, filters)
        organization_id = self._authorize(principal, project_id, request_id, selected)
        query = self._validate(query, top_k)
        started = time.perf_counter()
        embedding_started = time.perf_counter()
        vector = timed("embedding", self.provider.embed_query, query)
        embedding_ms = (time.perf_counter() - embedding_started) * 1000
        with unit_of_work(self.factory) as session:
            search_started = time.perf_counter()
            hits = self._dense_candidates(
                session, organization_id, project_id, vector, top_k, selected, approximate
            )
            dense_ms = (time.perf_counter() - search_started) * 1000
            description = self.provider.describe()
            return self._persist(
                session,
                organization_id,
                project_id,
                hits,
                RetrievalMethod.DENSE,
                query,
                top_k,
                started,
                embedding_ms,
                None,
                dense_ms,
                None,
                None,
                False,
                None,
                selected,
                {
                    "distance": "cosine",
                    "search": "hnsw" if approximate else "exact",
                    "model": description.model_id,
                    "revision": description.revision,
                },
                link,
            )

    def _fused(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        query: str,
        top_k: int,
        request_id: str,
        filters: RetrievalFilters,
        *,
        rerank: bool,
        approximate: bool,
        link: RetrievalLink | None,
    ) -> SearchResult:
        organization_id = self._authorize(principal, project_id, request_id, filters)
        query = self._validate(query, top_k)
        started = time.perf_counter()
        with unit_of_work(self.factory) as session:
            part = time.perf_counter()
            lexical = self._lexical_candidates(
                session, organization_id, project_id, query, self.rrf.lexical_depth, filters
            )
            lexical_ms = (time.perf_counter() - part) * 1000
            part = time.perf_counter()
            vector = timed("embedding", self.provider.embed_query, query)
            embedding_ms = (time.perf_counter() - part) * 1000
            part = time.perf_counter()
            dense = self._dense_candidates(
                session,
                organization_id,
                project_id,
                vector,
                self.rrf.dense_depth,
                filters,
                approximate,
            )
            dense_ms = (time.perf_counter() - part) * 1000
            part = time.perf_counter()
            fused_rows = timed("fusion", reciprocal_rank_fusion, lexical, dense, self.rrf)
            lexical_by_id = {hit.chunk_id: hit for hit in lexical}
            dense_by_id = {hit.chunk_id: hit for hit in dense}
            fused = []
            for item in fused_rows:
                base = (
                    lexical_by_id.get(item.candidate.chunk_id)
                    or dense_by_id[item.candidate.chunk_id]
                )
                lexical_hit, dense_hit = (
                    lexical_by_id.get(base.chunk_id),
                    dense_by_id.get(base.chunk_id),
                )
                fused.append(
                    replace(
                        base,
                        rank=item.fused_rank,
                        score=item.fused_score,
                        lexical_rank=lexical_hit.lexical_rank if lexical_hit else None,
                        cosine_distance=dense_hit.cosine_distance if dense_hit else None,
                        cosine_similarity=dense_hit.cosine_similarity if dense_hit else None,
                        lexical_component_rank=item.lexical_rank,
                        dense_component_rank=item.dense_rank,
                        lexical_rrf_contribution=item.lexical_contribution,
                        dense_rrf_contribution=item.dense_contribution,
                        fused_score=item.fused_score,
                        fused_rank=item.fused_rank,
                    )
                )
            fusion_ms = (time.perf_counter() - part) * 1000
            final, reranker_ms, fallback, category = fused, None, False, None
            if rerank:
                part = time.perf_counter()
                attempted = fused[: self.reranker_candidate_limit]
                try:
                    if self.reranker is None:
                        raise RerankerError("reranker is not configured")
                    scores = timed(
                        "reranking",
                        self.reranker.score,
                        query,
                        [
                            RerankCandidate(hit.chunk_id, hit.context_prefix, hit.evidence_text)
                            for hit in attempted
                        ],
                    )
                    score_map = {score.chunk_id: score for score in scores}
                    ordered = sorted(
                        attempted,
                        key=lambda hit: (
                            -score_map[hit.chunk_id].score,
                            hit.fused_rank or 0,
                            str(hit.chunk_id),
                        ),
                    )
                    final = [
                        replace(
                            hit,
                            rank=rank,
                            score=score_map[hit.chunk_id].score,
                            reranker_score=score_map[hit.chunk_id].score,
                            reranker_rank=rank,
                            reranker_truncated=score_map[hit.chunk_id].truncated,
                        )
                        for rank, hit in enumerate(ordered, 1)
                    ]
                except RerankerError as exc:
                    fallback, category, final = True, exc.category, fused
                reranker_ms = (time.perf_counter() - part) * 1000
            method = RetrievalMethod.FUSED_RERANKED if rerank else RetrievalMethod.FUSED
            final = [replace(hit, rank=rank) for rank, hit in enumerate(final[:top_k], 1)]
            configuration: dict[str, object] = {
                "version": "p07-v1",
                "search": "hnsw" if approximate else "exact",
                "rank_constant": self.rrf.rank_constant,
                "lexical_weight": self.rrf.lexical_weight,
                "dense_weight": self.rrf.dense_weight,
                "lexical_depth": self.rrf.lexical_depth,
                "dense_depth": self.rrf.dense_depth,
                "maximum_union": self.rrf.maximum_union,
                "fused_candidate_count": len(fused),
            }
            if rerank:
                description = self.reranker.describe() if self.reranker is not None else None
                configuration.update(
                    {
                        "reranker": asdict(description) if description else None,
                        "reranker_candidate_count": min(len(fused), self.reranker_candidate_limit),
                        "reranker_timeout_seconds": self.reranker_timeout_seconds,
                    }
                )
            return self._persist(
                session,
                organization_id,
                project_id,
                final,
                method,
                query,
                top_k,
                started,
                embedding_ms,
                lexical_ms,
                dense_ms,
                fusion_ms,
                reranker_ms,
                fallback,
                category,
                filters,
                configuration,
                link,
            )

    @measured("lexical")
    def _lexical_candidates(
        self,
        session: Session,
        organization_id: UUID,
        project_id: UUID,
        query: str,
        limit: int,
        filters: RetrievalFilters,
    ) -> list[SearchHit]:
        tsquery = func.websearch_to_tsquery("english", query)
        raw = func.ts_rank_cd(Chunk.lexical_vector, tsquery, 32).label("raw_score")
        statement = self._apply_filters(self._base_query(organization_id, project_id), filters)
        rows = session.execute(
            statement.add_columns(raw)
            .where(Chunk.lexical_vector.op("@@")(tsquery))
            .order_by(raw.desc(), Chunk.chunk_index, Chunk.id)
            .limit(limit)
        )
        return [self._row_hit(row, rank, lexical=float(row[3])) for rank, row in enumerate(rows, 1)]

    @measured("dense")
    def _dense_candidates(
        self,
        session: Session,
        organization_id: UUID,
        project_id: UUID,
        vector: list[float],
        limit: int,
        filters: RetrievalFilters,
        approximate: bool,
    ) -> list[SearchHit]:
        if approximate:
            session.execute(text("SET LOCAL hnsw.ef_search = 100"))
            session.execute(text("SET LOCAL hnsw.iterative_scan = 'strict_order'"))
        else:
            session.execute(text("SET LOCAL enable_indexscan = off"))
            session.execute(text("SET LOCAL enable_bitmapscan = off"))
        distance = Chunk.embedding.cosine_distance(vector).label("raw_score")
        statement = self._apply_filters(self._base_query(organization_id, project_id), filters)
        rows = session.execute(
            statement.add_columns(distance)
            .where(Chunk.embedding.is_not(None))
            .order_by(distance, Chunk.chunk_index, Chunk.id)
            .limit(limit)
        )
        return [
            self._row_hit(row, rank, distance=float(row[3])) for rank, row in enumerate(rows, 1)
        ]

    @staticmethod
    def _base_query(
        organization_id: UUID, project_id: UUID
    ) -> Select[tuple[Chunk, UUID, DocumentRole]]:
        return (
            select(Chunk, Document.id, Document.role)
            .join(IndexingRun, IndexingRun.id == Chunk.indexing_run_id)
            .join(ExtractionRun, ExtractionRun.id == Chunk.extraction_run_id)
            .join(DocumentVersion, DocumentVersion.id == Chunk.document_version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(
                Chunk.organization_id == organization_id,
                Chunk.project_id == project_id,
                IndexingRun.organization_id == organization_id,
                IndexingRun.project_id == project_id,
                ExtractionRun.organization_id == organization_id,
                ExtractionRun.project_id == project_id,
                DocumentVersion.organization_id == organization_id,
                DocumentVersion.project_id == project_id,
                Document.organization_id == organization_id,
                Document.project_id == project_id,
                IndexingRun.active.is_(True),
                IndexingRun.status == "ready",
                ExtractionRun.active.is_(True),
                IndexingRun.extraction_run_id == ExtractionRun.id,
            )
        )

    @staticmethod
    @measured("filters")
    def _apply_filters(
        statement: Select[tuple[Chunk, UUID, DocumentRole]], filters: RetrievalFilters
    ) -> Select[tuple[Chunk, UUID, DocumentRole]]:
        if filters.document_ids:
            statement = statement.where(Document.id.in_(filters.document_ids))
        if filters.document_version_ids:
            statement = statement.where(DocumentVersion.id.in_(filters.document_version_ids))
        if filters.document_roles:
            statement = statement.where(Document.role.in_(filters.document_roles))
        if filters.page_numbers:
            statement = statement.where(Chunk.page_number.in_(filters.page_numbers))
        if filters.page_range:
            statement = statement.where(
                Chunk.page_number.between(filters.page_range.start, filters.page_range.end)
            )
        if filters.section_path:
            for index, element in enumerate(filters.section_path):
                statement = statement.where(Chunk.section_path_json[index].astext == element)
        if filters.extraction_methods:
            statement = statement.where(Chunk.extraction_method.in_(filters.extraction_methods))
        if filters.quality_states:
            statement = statement.where(Chunk.quality_state.in_(filters.quality_states))
        if filters.language:
            statement = statement.where(Chunk.language == filters.language)
        return statement

    @measured("authorization")
    def _authorize(
        self,
        principal: AuthenticatedPrincipal,
        project_id: UUID,
        request_id: str,
        filters: RetrievalFilters,
    ) -> UUID:
        with self.factory() as session:
            project, _ = self.intake._authorize(
                IntakeRepository(session),
                principal,
                project_id,
                Permission.READ_PROJECT_CONTENT,
                request_id=request_id,
            )
        documents = [
            self.intake.get_document(principal, item, request_id=request_id)
            for item in filters.document_ids or []
        ]
        versions = [
            self.intake.get_version(principal, item, request_id=request_id)
            for item in filters.document_version_ids or []
        ]
        if any(item.project_id != project_id for item in documents):
            raise ResourceNotFound
        if any(item.project_id != project_id for item in versions):
            raise ResourceNotFound
        document_ids = {item.id for item in documents}
        if document_ids and any(item.document_id not in document_ids for item in versions):
            raise InvalidRetrievalFilter("document and version filters are contradictory")
        if filters.page_numbers or filters.page_range:
            media = [item.media_type for item in versions]
            if documents and not versions:
                media = [
                    version.media_type
                    for document in documents
                    for version in self.intake.list_versions(
                        principal, document.id, request_id=request_id
                    )
                ]
            if media and all(value.endswith("wordprocessingml.document") for value in media):
                raise InvalidRetrievalFilter("page filters cannot target DOCX-only evidence")
        return project.organization_id

    @staticmethod
    def _compat_filters(
        versions: list[UUID] | None, filters: RetrievalFilters | None
    ) -> RetrievalFilters:
        if versions is not None and filters is not None:
            raise InvalidRetrievalFilter("legacy version filter cannot be combined with filters")
        if filters is not None:
            return filters
        if versions is not None:
            return RetrievalFilters(document_version_ids=versions)
        return RetrievalFilters()

    @staticmethod
    def _row_hit(
        row: object, rank: int, *, lexical: float | None = None, distance: float | None = None
    ) -> SearchHit:
        chunk, document_id, role = row[0], row[1], row[2]  # type: ignore[index]
        similarity = None if distance is None else 1.0 - distance
        return SearchHit(
            rank,
            chunk.id,
            document_id,
            chunk.document_version_id,
            role.value,
            chunk.evidence_text,
            chunk.context_prefix,
            chunk.page_number,
            chunk.structural_path,
            tuple(chunk.section_path_json),
            chunk.extraction_method,
            chunk.quality_state,
            chunk.language,
            lexical if lexical is not None else similarity or 0.0,
            lexical,
            distance,
            similarity,
            indexing_run_id=chunk.indexing_run_id,
        )

    def _validate(self, query: str, top_k: int) -> str:
        value = query.strip()
        if not value:
            raise ValueError("query must not be empty")
        if len(value) > self.query_max_chars:
            raise InvalidRetrievalFilter("query exceeds configured limit")
        if not 1 <= top_k <= self.top_k_max:
            raise InvalidRetrievalFilter("top_k exceeds configured limit")
        return value

    @measured("persistence")
    def _persist(
        self,
        session: Session,
        organization_id: UUID,
        project_id: UUID,
        hits: list[SearchHit],
        method: RetrievalMethod,
        query: str,
        top_k: int,
        started: float,
        embedding_ms: float | None,
        lexical_ms: float | None,
        dense_ms: float | None,
        fusion_ms: float | None,
        reranker_ms: float | None,
        fallback: bool,
        category: str | None,
        filters: RetrievalFilters,
        configuration: dict[str, object],
        link: RetrievalLink | None,
    ) -> SearchResult:
        indexing_ids = sorted({hit.indexing_run_id for hit in hits if hit.indexing_run_id}, key=str)
        if indexing_ids:
            indexing_id = indexing_ids[0]
        else:
            active = session.scalar(
                select(IndexingRun)
                .where(
                    IndexingRun.organization_id == organization_id,
                    IndexingRun.project_id == project_id,
                    IndexingRun.active.is_(True),
                )
                .limit(1)
            )
            if active is None:
                raise InvalidIntakeState("index unavailable or stale")
            indexing_id = active.id
        total_ms = (time.perf_counter() - started) * 1000
        config = {
            **configuration,
            "filters": filters.canonical(),
            "filter_hash": filters.digest(),
            "indexing_run_ids": [str(x) for x in indexing_ids],
        }
        run = RetrievalRun(
            organization_id=organization_id,
            project_id=project_id,
            indexing_run_id=indexing_id,
            message_id=link.message_id if link else None,
            query_subquery_id=link.query_subquery_id if link else None,
            query_text=None,
            query_hash=hashlib.sha256(query.encode()).hexdigest(),
            intent=link.intent if link else QueryIntent.DIRECT_FACT,
            method=method,
            configuration=config,
            status=RunStatus.COMPLETED,
            completed_at=datetime.now(UTC),
            top_k=top_k,
            total_latency_ms=total_ms,
            query_embedding_latency_ms=embedding_ms,
            filter_hash=filters.digest(),
            lexical_latency_ms=lexical_ms,
            dense_search_latency_ms=dense_ms,
            fusion_latency_ms=fusion_ms,
            reranker_latency_ms=reranker_ms,
            fallback_used=fallback,
            fallback_category=category,
        )
        session.add(run)
        session.flush()
        for hit in hits:
            snapshot = {
                "document_id": str(hit.document_id),
                "document_version_id": str(hit.document_version_id),
                "document_role": hit.document_role,
                "page_number": hit.page_number,
                "structural_path": hit.structural_path,
                "section_path": hit.section_path,
                "extraction_method": hit.extraction_method,
                "quality_state": hit.quality_state,
                "language": hit.language,
                "reranker_truncated": hit.reranker_truncated,
            }
            session.add(
                RetrievalHit(
                    organization_id=organization_id,
                    project_id=project_id,
                    retrieval_run_id=run.id,
                    chunk_id=hit.chunk_id,
                    rank=hit.rank,
                    score=hit.score,
                    method=method,
                    lexical_rank=hit.lexical_rank,
                    cosine_distance=hit.cosine_distance,
                    cosine_similarity=hit.cosine_similarity,
                    provenance_snapshot=snapshot,
                    lexical_component_rank=hit.lexical_component_rank,
                    dense_component_rank=hit.dense_component_rank,
                    lexical_rrf_contribution=hit.lexical_rrf_contribution,
                    dense_rrf_contribution=hit.dense_rrf_contribution,
                    fused_score=hit.fused_score,
                    fused_rank=hit.fused_rank,
                    reranker_score=hit.reranker_score,
                    reranker_rank=hit.reranker_rank,
                )
            )
        RETRIEVAL_HITS.labels(method.value).observe(len(hits))
        event("retrieval_completed", category=method.value)
        if fallback:
            event("reranker_fallback", status="error", category=category or "unavailable")
        return SearchResult(
            run.id,
            method,
            tuple(hits),
            total_ms,
            embedding_ms,
            lexical_ms,
            dense_ms,
            fusion_ms,
            reranker_ms,
            fallback,
            category,
            filters.canonical(),
            config,
        )
