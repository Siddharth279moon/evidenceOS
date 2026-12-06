from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, func, literal_column, select, update
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.domain.enums import (
    AuditOutcome,
    EmbeddingStatus,
    IndexingStatus,
    ProcessingStatus,
    SecurityAction,
)
from evidenceos.indexing.chunking import (
    ChunkingConfig,
    SourceBlock,
    SourceCell,
    SourceTable,
    StructureAwareChunker,
)
from evidenceos.indexing.embeddings import (
    BGEEmbeddingProvider,
    EmbeddingProvider,
    TransientEmbeddingError,
    validate_embedding,
)
from evidenceos.intake.services import IntakeService, InvalidIntakeState
from evidenceos.observability import measured, traceparent
from evidenceos.persistence.intake_repositories import IntakeRepository
from evidenceos.persistence.models import (
    Chunk,
    ChunkBlockProvenance,
    ChunkCellProvenance,
    ChunkTableProvenance,
    ExtractedTable,
    ExtractedTableCell,
    ExtractionBlock,
    ExtractionRun,
    IndexingOutbox,
    IndexingRun,
)
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import unit_of_work
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import ResourceNotFound
from evidenceos.security.policy import Permission

LEXICAL_CONFIGURATION = {
    "name": "PostgreSQL full-text cover-density baseline",
    "text_search_config": "english",
    "ranking": "ts_rank_cd",
    "context_weight": "A",
    "evidence_weight": "B",
}
INDEX_CONFIGURATION = {
    "distance": "cosine",
    "operator": "<=>",
    "hnsw_ef_search": 100,
    "hnsw_iterative_scan": "strict_order",
}


def _fingerprint(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class IndexingService:
    def __init__(self, factory: sessionmaker[Session], intake: IntakeService) -> None:
        self.factory = factory
        self.intake = intake

    def request(
        self,
        principal: AuthenticatedPrincipal,
        version_id: UUID,
        request_id: str,
        *,
        config: ChunkingConfig | None = None,
        provider_name: str = "bge",
    ) -> IndexingRun:
        version = self.intake.get_version(principal, version_id, request_id=request_id)
        cfg = config or ChunkingConfig()
        with unit_of_work(self.factory) as session:
            self.intake._authorize(
                IntakeRepository(session),
                principal,
                version.project_id,
                Permission.EDIT_PROJECT_CONTENT,
                request_id=request_id,
            )
            extraction = session.scalar(
                select(ExtractionRun).where(
                    ExtractionRun.document_version_id == version.id,
                    ExtractionRun.active.is_(True),
                    ExtractionRun.status.in_(
                        [ProcessingStatus.READY, ProcessingStatus.NEEDS_REVIEW]
                    ),
                )
            )
            if extraction is None:
                raise InvalidIntakeState("active extraction unavailable")
            provider = _provider_description(provider_name)
            embedding_fingerprint = _fingerprint(provider)
            existing = session.scalar(
                select(IndexingRun)
                .where(
                    IndexingRun.extraction_run_id == extraction.id,
                    IndexingRun.chunker_configuration_fingerprint == cfg.fingerprint,
                    IndexingRun.embedding_configuration_fingerprint == embedding_fingerprint,
                )
                .order_by(IndexingRun.created_at.desc())
            )
            if existing is not None and existing.status in {
                IndexingStatus.QUEUED,
                IndexingStatus.CHUNKING,
                IndexingStatus.EMBEDDING,
                IndexingStatus.INDEXING,
                IndexingStatus.READY,
            }:
                return existing
            run = IndexingRun(
                organization_id=version.organization_id,
                project_id=version.project_id,
                document_version_id=version.id,
                extraction_run_id=extraction.id,
                status=IndexingStatus.QUEUED,
                active=False,
                chunker_name=StructureAwareChunker.name,
                chunker_version=StructureAwareChunker.version,
                chunker_configuration=cfg.__dict__,
                chunker_configuration_fingerprint=cfg.fingerprint,
                embedding_provider=provider["provider"],
                embedding_model=provider["model_id"],
                embedding_revision=provider["revision"],
                embedding_dimension=provider["dimension"],
                embedding_configuration_fingerprint=embedding_fingerprint,
                lexical_configuration=LEXICAL_CONFIGURATION,
                index_configuration=INDEX_CONFIGURATION,
            )
            session.add(run)
            session.flush()
            session.add(
                IndexingOutbox(
                    organization_id=run.organization_id,
                    project_id=run.project_id,
                    indexing_run_id=run.id,
                    traceparent=traceparent(),
                )
            )
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=run.organization_id,
                project_id=run.project_id,
                action=SecurityAction.REQUEST_INDEXING,
                outcome=AuditOutcome.SUCCESS,
                reason_code="indexing_queued",
                request_id=request_id,
                resource_type="indexing_run",
                resource_id=run.id,
            )
            return run

    def status(
        self, principal: AuthenticatedPrincipal, version_id: UUID, request_id: str
    ) -> IndexingRun:
        self.intake.get_version(principal, version_id, request_id=request_id)
        with self.factory() as session:
            run = session.scalar(
                select(IndexingRun)
                .where(IndexingRun.document_version_id == version_id)
                .order_by(IndexingRun.created_at.desc())
            )
            if run is None:
                raise ResourceNotFound
            return run

    def cancel(
        self, principal: AuthenticatedPrincipal, run_id: UUID, request_id: str
    ) -> IndexingRun:
        with unit_of_work(self.factory) as session:
            run = session.scalar(
                select(IndexingRun).where(IndexingRun.id == run_id).with_for_update()
            )
            if run is None:
                raise ResourceNotFound
            self.intake._authorize(
                IntakeRepository(session),
                principal,
                run.project_id,
                Permission.EDIT_PROJECT_CONTENT,
                request_id=request_id,
            )
            if run.status == IndexingStatus.CANCELLED:
                return run
            if run.status not in {
                IndexingStatus.QUEUED,
                IndexingStatus.CHUNKING,
                IndexingStatus.EMBEDDING,
                IndexingStatus.INDEXING,
            }:
                raise InvalidIntakeState("indexing run cannot be cancelled")
            run.status, run.active, run.completed_at = (
                IndexingStatus.CANCELLED,
                False,
                datetime.now(UTC),
            )
            run.error_category, run.error_code = "cancelled", "USER_CANCELLED"
            outbox = session.scalar(
                select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id)
            )
            if outbox is not None:
                outbox.terminal_at = datetime.now(UTC)
            SecurityRepository(session).append_audit(
                actor_user_id=principal.user_id,
                organization_id=run.organization_id,
                project_id=run.project_id,
                action=SecurityAction.CANCEL_INDEXING,
                outcome=AuditOutcome.SUCCESS,
                reason_code="cancelled",
                request_id=request_id,
                resource_type="indexing_run",
                resource_id=run.id,
            )
            return run


def _provider_description(name: str) -> dict[str, object]:
    if name == "deterministic-test":
        return {
            "provider": name,
            "model_id": "sha256-projection",
            "revision": "1",
            "dimension": 768,
            "normalized": True,
        }
    return {
        "provider": "sentence-transformers",
        "model_id": "BAAI/bge-base-en-v1.5",
        "revision": "a5beb1e3e68b9ab74eb54cfd186867f64f240e1a",
        "dimension": 768,
        "normalized": True,
        "query_instruction": "Represent this sentence for searching relevant passages: ",
    }


def enqueue_indexing_for_extraction(session: Session, extraction: ExtractionRun) -> IndexingRun:
    """Reliable P05-to-P06 boundary; called in the extraction activation transaction."""
    cfg = ChunkingConfig()
    provider = _provider_description("bge")
    embedding_fingerprint = _fingerprint(provider)
    existing = session.scalar(
        select(IndexingRun).where(
            IndexingRun.extraction_run_id == extraction.id,
            IndexingRun.chunker_configuration_fingerprint == cfg.fingerprint,
            IndexingRun.embedding_configuration_fingerprint == embedding_fingerprint,
        )
    )
    if existing is not None:
        return existing
    run = IndexingRun(
        organization_id=extraction.organization_id,
        project_id=extraction.project_id,
        document_version_id=extraction.document_version_id,
        extraction_run_id=extraction.id,
        status=IndexingStatus.QUEUED,
        active=False,
        chunker_name=StructureAwareChunker.name,
        chunker_version=StructureAwareChunker.version,
        chunker_configuration=cfg.__dict__,
        chunker_configuration_fingerprint=cfg.fingerprint,
        embedding_provider=provider["provider"],
        embedding_model=provider["model_id"],
        embedding_revision=provider["revision"],
        embedding_dimension=provider["dimension"],
        embedding_configuration_fingerprint=embedding_fingerprint,
        lexical_configuration=LEXICAL_CONFIGURATION,
        index_configuration=INDEX_CONFIGURATION,
    )
    session.add(run)
    session.flush()
    session.add(
        IndexingOutbox(
            organization_id=run.organization_id,
            project_id=run.project_id,
            indexing_run_id=run.id,
            traceparent=traceparent(),
        )
    )
    return run


class IndexingProcessor:
    def __init__(
        self,
        factory: sessionmaker[Session],
        provider: EmbeddingProvider | None = None,
        *,
        batch_size: int = 16,
    ) -> None:
        if not 1 <= batch_size <= 128:
            raise ValueError("invalid embedding batch size")
        self.factory = factory
        self.provider = provider
        self.batch_size = batch_size

    @measured("indexing")
    def process(self, run_id: UUID) -> str:
        try:
            return self._process(run_id)
        except Exception as exc:
            with unit_of_work(self.factory) as session:
                run = session.get(IndexingRun, run_id)
                if run is not None and run.status != IndexingStatus.CANCELLED:
                    run.status, run.active = IndexingStatus.FAILED, False
                    run.error_category = "indexing"
                    run.error_code = (
                        "EMBEDDING_TRANSIENT"
                        if isinstance(exc, TransientEmbeddingError)
                        else "INDEXING_FAILED"
                    )
                    SecurityRepository(session).append_audit(
                        organization_id=run.organization_id,
                        project_id=run.project_id,
                        action=SecurityAction.INDEXING_FAILED,
                        outcome=AuditOutcome.FAILURE,
                        reason_code="indexing_failed",
                        request_id=f"worker-{run.id}",
                        resource_type="indexing_run",
                        resource_id=run.id,
                    )
            raise

    def fail_dependency(self, run_id: UUID, code: str) -> None:
        with unit_of_work(self.factory) as session:
            run = session.scalar(
                select(IndexingRun).where(IndexingRun.id == run_id).with_for_update()
            )
            if run is not None and run.status != IndexingStatus.READY:
                run.status, run.active = IndexingStatus.FAILED, False
                run.error_category, run.error_code = "dependency", code
                run.completed_at = datetime.now(UTC)

    def _process(self, run_id: UUID) -> str:
        with unit_of_work(self.factory) as session:
            run = session.scalar(
                select(IndexingRun).where(IndexingRun.id == run_id).with_for_update()
            )
            if run is None or run.status in {IndexingStatus.CANCELLED, IndexingStatus.STALE}:
                return "ignored"
            if run.status == IndexingStatus.READY:
                return "duplicate"
            if run.status == IndexingStatus.FAILED and run.error_code != "EMBEDDING_TRANSIENT":
                return "duplicate"
            extraction = session.get(ExtractionRun, run.extraction_run_id)
            if extraction is None or not extraction.active:
                run.status, run.active, run.error_code = (
                    IndexingStatus.STALE,
                    False,
                    "EXTRACTION_SUPERSEDED",
                )
                return "stale"
            run.status, run.started_at = (
                IndexingStatus.CHUNKING,
                run.started_at or datetime.now(UTC),
            )
            run.error_category = None
            run.error_code = None
            session.execute(delete(Chunk).where(Chunk.indexing_run_id == run.id))
            blocks = self._blocks(session, run)
            tables = self._tables(session, run)
            cfg = ChunkingConfig(**run.chunker_configuration)
            provider = self.provider or BGEEmbeddingProvider()
            chunker = StructureAwareChunker(provider, cfg)
            drafts = chunker.chunk(blocks, tables)
            for draft in drafts:
                chunk = Chunk(
                    organization_id=run.organization_id,
                    project_id=run.project_id,
                    document_version_id=run.document_version_id,
                    extraction_run_id=run.extraction_run_id,
                    indexing_run_id=run.id,
                    page_id=draft.page_id,
                    page_number=draft.page_number,
                    structural_path=draft.structural_path,
                    section_path_json=list(draft.section_path),
                    chunk_index=draft.index,
                    evidence_text=draft.evidence_text,
                    context_prefix=draft.context_prefix,
                    embedding_text=draft.embedding_text,
                    language="en",
                    evidence_token_count=draft.evidence_tokens,
                    context_token_count=draft.context_tokens,
                    total_token_count=draft.evidence_tokens + draft.context_tokens,
                    character_count=len(draft.evidence_text),
                    content_sha256=draft.content_sha256,
                    chunker_version=run.chunker_version,
                    configuration_fingerprint=run.chunker_configuration_fingerprint,
                    embedding_status=EmbeddingStatus.PENDING,
                    extraction_method=draft.extraction_method,
                    quality_state=draft.quality_state,
                    metadata_json={},
                )
                session.add(chunk)
                session.flush()
                for span in draft.block_spans:
                    session.add(
                        ChunkBlockProvenance(
                            organization_id=run.organization_id,
                            project_id=run.project_id,
                            chunk_id=chunk.id,
                            extraction_block_id=span.block_id,
                            source_order=span.source_order,
                            source_char_start=span.source_start,
                            source_char_end=span.source_end,
                            chunk_char_start=span.chunk_start,
                            chunk_char_end=span.chunk_end,
                            source_locator=span.source_locator,
                            section_path_json=list(span.section_path),
                            extraction_method=span.extraction_method,
                        )
                    )
                if draft.table_span:
                    table_span = draft.table_span
                    session.add(
                        ChunkTableProvenance(
                            organization_id=run.organization_id,
                            project_id=run.project_id,
                            chunk_id=chunk.id,
                            table_id=table_span.table_id,
                            source_order=table_span.source_order,
                            first_row=table_span.first_row,
                            last_row=table_span.last_row,
                            chunk_char_start=table_span.chunk_start,
                            chunk_char_end=table_span.chunk_end,
                            source_locator=table_span.source_locator,
                            section_path_json=list(table_span.section_path),
                            header_repeated=table_span.header_repeated,
                        )
                    )
                    for cell in table_span.cells:
                        session.add(
                            ChunkCellProvenance(
                                organization_id=run.organization_id,
                                project_id=run.project_id,
                                chunk_id=chunk.id,
                                cell_id=cell.cell_id,
                                source_order=cell.source_order,
                                source_char_start=cell.source_start,
                                source_char_end=cell.source_end,
                                chunk_char_start=cell.chunk_start,
                                chunk_char_end=cell.chunk_end,
                            )
                        )
            run.chunk_count = len(drafts)
            run.canonical_hash = chunker.canonical_hash(drafts)

        with unit_of_work(self.factory) as session:
            run = session.get(IndexingRun, run_id)
            assert run is not None
            if run.status == IndexingStatus.CANCELLED:
                return "cancelled"
            run.status = IndexingStatus.EMBEDDING
            chunk_ids = list(
                session.scalars(
                    select(Chunk.id)
                    .where(Chunk.indexing_run_id == run.id)
                    .order_by(Chunk.chunk_index)
                )
            )
        provider = self.provider or BGEEmbeddingProvider()
        for start in range(0, len(chunk_ids), self.batch_size):
            with unit_of_work(self.factory) as session:
                run = session.get(IndexingRun, run_id)
                assert run is not None
                if run.status == IndexingStatus.CANCELLED:
                    return "cancelled"
                batch = list(
                    session.scalars(
                        select(Chunk)
                        .where(Chunk.id.in_(chunk_ids[start : start + self.batch_size]))
                        .order_by(Chunk.chunk_index)
                    )
                )
                vectors = provider.embed_documents([chunk.embedding_text for chunk in batch])
                if len(vectors) != len(batch):
                    raise ValueError("embedding batch cardinality mismatch")
                for chunk, vector in zip(batch, vectors, strict=True):
                    validate_embedding(vector)
                    chunk.embedding = vector
                    chunk.embedding_model = run.embedding_model
                    chunk.embedding_revision = run.embedding_revision
                    chunk.embedding_status = EmbeddingStatus.COMPLETE
                    chunk.lexical_vector = func.setweight(
                        func.to_tsvector("english", func.coalesce(chunk.context_prefix, "")),
                        literal_column("'A'"),
                    ).op("||")(
                        func.setweight(
                            func.to_tsvector("english", chunk.evidence_text),
                            literal_column("'B'"),
                        )
                    )
                run.embedded_chunk_count = start + len(batch)
        with unit_of_work(self.factory) as session:
            run = session.scalar(
                select(IndexingRun).where(IndexingRun.id == run_id).with_for_update()
            )
            assert run is not None
            if run.status == IndexingStatus.CANCELLED:
                return "cancelled"
            run.status = IndexingStatus.INDEXING
            if run.chunk_count != run.embedded_chunk_count:
                raise ValueError("incomplete embedding run")
            session.execute(
                update(IndexingRun)
                .where(
                    IndexingRun.document_version_id == run.document_version_id,
                    IndexingRun.active.is_(True),
                    IndexingRun.id != run.id,
                )
                .values(active=False, status=IndexingStatus.STALE, superseded_at=datetime.now(UTC))
            )
            run.status, run.active, run.completed_at = IndexingStatus.READY, True, datetime.now(UTC)
            outbox = session.scalar(
                select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id)
            )
            if outbox is not None:
                outbox.terminal_at = datetime.now(UTC)
            SecurityRepository(session).append_audit(
                organization_id=run.organization_id,
                project_id=run.project_id,
                action=SecurityAction.INDEXING_COMPLETED,
                outcome=AuditOutcome.SUCCESS,
                reason_code="index_ready",
                request_id=f"worker-{run.id}",
                resource_type="indexing_run",
                resource_id=run.id,
            )
        return "ready"

    @staticmethod
    def _blocks(session: Session, run: IndexingRun) -> list[SourceBlock]:
        rows = session.scalars(
            select(ExtractionBlock)
            .where(ExtractionBlock.extraction_run_id == run.extraction_run_id)
            .order_by(
                ExtractionBlock.page_number.nullslast(),
                ExtractionBlock.structural_path,
                ExtractionBlock.block_order,
            )
        )
        return [
            SourceBlock(
                row.id,
                row.block_order,
                row.block_kind,
                row.text,
                row.source_locator,
                row.extraction_method,
                row.quality_state,
                row.page_id,
                row.page_number,
                row.structural_path,
                tuple(row.section_path_json),
            )
            for row in rows
        ]

    @staticmethod
    def _tables(session: Session, run: IndexingRun) -> list[SourceTable]:
        values = []
        tables = session.scalars(
            select(ExtractedTable)
            .where(ExtractedTable.extraction_run_id == run.extraction_run_id)
            .order_by(
                ExtractedTable.page_number.nullslast(),
                ExtractedTable.structural_path,
                ExtractedTable.table_order,
            )
        )
        for table in tables:
            cells = session.scalars(
                select(ExtractedTableCell)
                .where(ExtractedTableCell.table_id == table.id)
                .order_by(ExtractedTableCell.row_index, ExtractedTableCell.column_index)
            )
            values.append(
                SourceTable(
                    table.id,
                    table.table_order,
                    table.rendered_text,
                    table.source_locator,
                    tuple(
                        SourceCell(cell.id, cell.row_index, cell.column_index, cell.text)
                        for cell in cells
                    ),
                    table.page_id,
                    table.page_number,
                    table.structural_path,
                    tuple(table.section_path_json),
                )
            )
        return values


def invalidate_indexes(session: Session, extraction_run_id: UUID) -> int:
    """P05 reprocessing hook: stale indexes before replacing their source evidence."""
    result = session.execute(
        update(IndexingRun)
        .where(IndexingRun.extraction_run_id == extraction_run_id, IndexingRun.active.is_(True))
        .values(
            active=False,
            status=IndexingStatus.STALE,
            superseded_at=datetime.now(UTC),
            error_code="EXTRACTION_SUPERSEDED",
        )
    )
    return int(result.rowcount or 0)
