from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.config import Settings
from evidenceos.domain.enums import (
    DocumentRole,
    EmbeddingStatus,
    IndexingStatus,
    OrganizationRole,
    ProcessingStatus,
    ProjectRole,
)
from evidenceos.indexing.chunking import ChunkingConfig
from evidenceos.indexing.embeddings import (
    DeterministicEmbeddingProvider,
    TransientEmbeddingError,
)
from evidenceos.indexing.outbox import IndexingOutboxRelay
from evidenceos.indexing.service import (
    IndexingProcessor,
    IndexingService,
    enqueue_indexing_for_extraction,
)
from evidenceos.intake.services import IntakeService
from evidenceos.intake.storage import ObjectStorage
from evidenceos.persistence.models import (
    Chunk,
    ChunkBlockProvenance,
    Document,
    DocumentVersion,
    ExtractionBlock,
    ExtractionRun,
    IndexingOutbox,
    IndexingRun,
    Organization,
    OrganizationMembership,
    Page,
    Project,
    ProjectMembership,
    RetrievalHit,
    User,
)
from evidenceos.persistence.session import create_session_factory, unit_of_work
from evidenceos.retrieval.service import RetrievalService
from evidenceos.security.context import AuthenticatedPrincipal

pytestmark = pytest.mark.integration


def seed(
    factory: sessionmaker[Session], suffix: str, *, two_chunks: bool = False
) -> tuple[AuthenticatedPrincipal, Project, DocumentVersion, IndexingRun]:
    with unit_of_work(factory) as session:
        user = User(email=f"p06-{suffix}@example.test", display_name="P06")
        organization = Organization(name=f"P06 {suffix}", slug=f"p06-{suffix}")
        session.add_all([user, organization])
        session.flush()
        session.add(
            OrganizationMembership(
                organization_id=organization.id, user_id=user.id, role=OrganizationRole.OWNER
            )
        )
        project = Project(organization_id=organization.id, name="P06", slug="p06")
        session.add(project)
        session.flush()
        session.add(
            ProjectMembership(
                organization_id=organization.id,
                project_id=project.id,
                user_id=user.id,
                role=ProjectRole.EDITOR,
            )
        )
        document = Document(
            organization_id=organization.id,
            project_id=project.id,
            title="Limits",
            role=DocumentRole.PROJECT_SPECIFICATION,
        )
        session.add(document)
        session.flush()
        version = DocumentVersion(
            organization_id=organization.id,
            project_id=project.id,
            document_id=document.id,
            version_number=1,
            filename="redacted.pdf",
            media_type="application/pdf",
            storage_key=f"test/{uuid4()}",
            checksum_sha256="a" * 64,
            byte_size=100,
            processing_status=ProcessingStatus.READY,
        )
        session.add(version)
        session.flush()
        extraction = ExtractionRun(
            organization_id=organization.id,
            project_id=project.id,
            document_version_id=version.id,
            status=ProcessingStatus.READY,
            active=True,
            parser_name="fixture",
            parser_version="1",
            configuration_fingerprint="b" * 64,
            source_checksum_sha256="a" * 64,
            canonical_hash="c" * 64,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
        session.add(extraction)
        session.flush()
        page = Page(
            organization_id=organization.id,
            project_id=project.id,
            document_version_id=version.id,
            extraction_run_id=extraction.id,
            page_number=1,
            text="Maximum pressure is ten bar.",
            native_text="Maximum pressure is ten bar.",
            extraction_method="native",
            parser_version="1",
            quality_state="high",
        )
        session.add(page)
        session.flush()
        session.add(
            ExtractionBlock(
                organization_id=organization.id,
                project_id=project.id,
                document_version_id=version.id,
                extraction_run_id=extraction.id,
                page_id=page.id,
                page_number=1,
                structural_path=None,
                source_locator="pdf:page:1:block:0",
                block_order=0,
                block_kind="text",
                text="Maximum pressure is ten bar.",
                original_text="Maximum pressure is ten bar.",
                section_path_json=["Operating limits"],
                extraction_method="native",
                parser_version="1",
                quality_state="high",
            )
        )
        if two_chunks:
            session.add(
                ExtractionBlock(
                    organization_id=organization.id,
                    project_id=project.id,
                    document_version_id=version.id,
                    extraction_run_id=extraction.id,
                    page_id=page.id,
                    page_number=1,
                    structural_path=None,
                    source_locator="pdf:page:1:block:1",
                    block_order=1,
                    block_kind="list",
                    text="Relief valve inspection is annual.",
                    original_text="Relief valve inspection is annual.",
                    section_path_json=["Maintenance"],
                    extraction_method="native",
                    parser_version="1",
                    quality_state="high",
                )
            )
        run = enqueue_indexing_for_extraction(session, extraction)
        principal = AuthenticatedPrincipal(
            user.id, uuid4(), user.email, user.display_name, datetime.now(UTC)
        )
        return principal, project, version, run


@pytest.mark.parametrize("approximate", [False, True])
def test_live_indexing_and_tenant_scoped_retrieval(p02_engine: Engine, approximate: bool) -> None:
    factory = create_session_factory(p02_engine)
    suffix = uuid4().hex
    principal, project, version, run = seed(factory, suffix)
    _, other_project, _, other_run = seed(factory, suffix + "-other")
    processor = IndexingProcessor(factory, DeterministicEmbeddingProvider(), batch_size=1)
    assert processor.process(run.id) == "ready"
    assert processor.process(run.id) == "duplicate"
    assert processor.process(other_run.id) == "ready"
    intake = IntakeService(Settings(), factory, cast(ObjectStorage, object()))
    retrieval = RetrievalService(factory, intake, DeterministicEmbeddingProvider())
    lexical = retrieval.lexical(principal, project.id, "pressure", 5, "p06-test")
    dense = retrieval.dense(
        principal,
        project.id,
        "Operating limits\nMaximum pressure is ten bar.",
        5,
        "p06-test",
        approximate=approximate,
    )
    assert [hit.document_version_id for hit in lexical.hits] == [version.id]
    assert [hit.document_version_id for hit in dense.hits] == [version.id]
    assert lexical.hits[0].lexical_rank is not None
    assert dense.hits[0].cosine_distance == pytest.approx(0.0, abs=1e-5)
    assert dense.hits[0].cosine_similarity == pytest.approx(1.0, abs=1e-5)
    assert other_project.id != project.id
    with unit_of_work(factory) as session:
        chunks = list(session.scalars(select(Chunk).where(Chunk.indexing_run_id == run.id)))
        assert len(chunks) == 1
        assert (
            session.scalar(
                select(ChunkBlockProvenance).where(ChunkBlockProvenance.chunk_id == chunks[0].id)
            )
            is not None
        )
        assert chunks[0].evidence_text == "Maximum pressure is ten bar."
        assert chunks[0].context_prefix == "Operating limits"


class BrokenProvider(DeterministicEmbeddingProvider):
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        del texts
        raise RuntimeError("controlled provider failure")


def test_failed_embedding_run_stays_inactive(p02_engine: Engine) -> None:
    factory = create_session_factory(p02_engine)
    _, _, _, run = seed(factory, uuid4().hex)
    with pytest.raises(RuntimeError, match="controlled"):
        IndexingProcessor(factory, BrokenProvider()).process(run.id)
    with unit_of_work(factory) as session:
        failed = session.get(IndexingRun, run.id)
        assert failed is not None
        assert failed.status == IndexingStatus.FAILED and not failed.active
        assert failed.error_code == "INDEXING_FAILED"


class FailSecondBatchOnce(DeterministicEmbeddingProvider):
    def __init__(self) -> None:
        self.calls = 0

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.calls == 2:
            raise TransientEmbeddingError("controlled transient failure")
        return super().embed_documents(texts)


def test_partial_batch_retry_reuses_run_without_duplicate_vectors(p02_engine: Engine) -> None:
    factory = create_session_factory(p02_engine)
    _, _, _, run = seed(factory, uuid4().hex, two_chunks=True)
    provider = FailSecondBatchOnce()
    processor = IndexingProcessor(factory, provider, batch_size=1)
    with pytest.raises(TransientEmbeddingError, match="controlled transient"):
        processor.process(run.id)
    with unit_of_work(factory) as session:
        failed = session.get(IndexingRun, run.id)
        assert failed is not None and failed.status == IndexingStatus.FAILED
        statuses = list(
            session.scalars(
                select(Chunk.embedding_status)
                .where(Chunk.indexing_run_id == run.id)
                .order_by(Chunk.chunk_index)
            )
        )
        assert statuses == [EmbeddingStatus.COMPLETE, EmbeddingStatus.PENDING]

    assert processor.process(run.id) == "ready"
    with unit_of_work(factory) as session:
        ready = session.get(IndexingRun, run.id)
        assert ready is not None and ready.status == IndexingStatus.READY and ready.active
        assert ready.error_category is None and ready.error_code is None
        chunks = list(session.scalars(select(Chunk).where(Chunk.indexing_run_id == run.id)))
        assert len(chunks) == 2
        assert all(chunk.embedding_status == EmbeddingStatus.COMPLETE for chunk in chunks)


class CancelAfterFirstBatch(DeterministicEmbeddingProvider):
    def __init__(self, factory: sessionmaker[Session], run_id: UUID) -> None:
        self.factory = factory
        self.run_id = run_id
        self.calls = 0

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        vectors = super().embed_documents(texts)
        if self.calls == 1:
            with unit_of_work(self.factory) as session:
                run = session.get(IndexingRun, self.run_id)
                assert run is not None
                run.status = IndexingStatus.CANCELLED
                run.active = False
        return vectors


def test_cancellation_is_honored_between_embedding_batches(p02_engine: Engine) -> None:
    factory = create_session_factory(p02_engine)
    _, _, _, run = seed(factory, uuid4().hex, two_chunks=True)
    provider = CancelAfterFirstBatch(factory, run.id)
    assert IndexingProcessor(factory, provider, batch_size=1).process(run.id) == "cancelled"
    with unit_of_work(factory) as session:
        cancelled = session.get(IndexingRun, run.id)
        assert cancelled is not None and cancelled.status == IndexingStatus.CANCELLED
        assert not cancelled.active and cancelled.embedded_chunk_count == 1


class ControlledPublisher:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.ids: list[UUID] = []

    def publish(self, run_id: UUID) -> str:
        self.ids.append(run_id)
        if self.fail:
            raise RuntimeError("controlled dispatch failure")
        return "task-id"


def test_indexing_outbox_failure_remains_pending_then_recovers(p02_engine: Engine) -> None:
    factory = create_session_factory(p02_engine)
    _, _, _, run = seed(factory, uuid4().hex)
    with unit_of_work(factory) as session:
        session.execute(
            update(IndexingOutbox)
            .where(IndexingOutbox.indexing_run_id != run.id)
            .values(terminal_at=datetime.now(UTC))
        )
        row = session.scalar(select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id))
        assert row is not None
        row.available_at = datetime.now(UTC) - timedelta(seconds=1)
    failing = ControlledPublisher(True)
    assert IndexingOutboxRelay(factory, failing).dispatch() == 0
    with unit_of_work(factory) as session:
        row = session.scalar(select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id))
        assert row is not None and row.dispatch_attempts == 1 and row.dispatched_at is None
        row.available_at = datetime.now(UTC)
    recovered = ControlledPublisher(False)
    assert IndexingOutboxRelay(factory, recovered).dispatch() == 1
    with unit_of_work(factory) as session:
        row = session.scalar(select(IndexingOutbox).where(IndexingOutbox.indexing_run_id == run.id))
        assert row is not None and row.dispatched_at is not None


def test_index_request_replay_changed_configuration_and_atomic_supersession(
    p02_engine: Engine,
) -> None:
    factory = create_session_factory(p02_engine)
    principal, _, version, first = seed(factory, uuid4().hex)
    intake = IntakeService(Settings(), factory, cast(ObjectStorage, object()))
    service = IndexingService(factory, intake)
    assert service.request(principal, version.id, "same-config").id == first.id
    processor = IndexingProcessor(factory, DeterministicEmbeddingProvider())
    assert processor.process(first.id) == "ready"
    assert service.request(principal, version.id, "ready-replay").id == first.id

    changed = service.request(
        principal,
        version.id,
        "changed-config",
        config=ChunkingConfig(target_tokens=319),
    )
    assert changed.id != first.id
    assert processor.process(changed.id) == "ready"
    with unit_of_work(factory) as session:
        old = session.get(IndexingRun, first.id)
        active = session.get(IndexingRun, changed.id)
        assert old is not None and old.status == IndexingStatus.STALE and not old.active
        assert active is not None and active.status == IndexingStatus.READY and active.active


def test_cancelled_and_extraction_mismatched_runs_never_activate(p02_engine: Engine) -> None:
    factory = create_session_factory(p02_engine)
    principal, _, _, cancelled = seed(factory, uuid4().hex)
    intake = IntakeService(Settings(), factory, cast(ObjectStorage, object()))
    service = IndexingService(factory, intake)
    assert service.cancel(principal, cancelled.id, "cancel-test").status == IndexingStatus.CANCELLED
    processor = IndexingProcessor(factory, DeterministicEmbeddingProvider())
    assert processor.process(cancelled.id) == "ignored"

    _, _, _, stale = seed(factory, uuid4().hex)
    with unit_of_work(factory) as session:
        extraction = session.get(ExtractionRun, stale.extraction_run_id)
        assert extraction is not None
        extraction.active = False
    assert processor.process(stale.id) == "stale"
    with unit_of_work(factory) as session:
        stale_run = session.get(IndexingRun, stale.id)
        assert stale_run is not None and stale_run.status == IndexingStatus.STALE
        assert not stale_run.active


def test_reprocessing_source_cleanup_cascades_obsolete_retrieval_hits(
    p02_engine: Engine,
) -> None:
    factory = create_session_factory(p02_engine)
    principal, project, version, run = seed(factory, uuid4().hex)
    IndexingProcessor(factory, DeterministicEmbeddingProvider()).process(run.id)
    intake = IntakeService(Settings(), factory, cast(ObjectStorage, object()))
    RetrievalService(factory, intake, DeterministicEmbeddingProvider()).lexical(
        principal, project.id, "pressure", 5, "p06-reprocess-test"
    )

    with unit_of_work(factory) as session:
        hit_id = session.scalar(
            select(RetrievalHit.id)
            .join(Chunk, RetrievalHit.chunk_id == Chunk.id)
            .where(Chunk.indexing_run_id == run.id)
        )
        assert hit_id is not None
        session.execute(
            delete(ExtractionBlock).where(ExtractionBlock.document_version_id == version.id)
        )
        session.execute(delete(Page).where(Page.document_version_id == version.id))

    with unit_of_work(factory) as session:
        assert session.scalar(select(Chunk.id).where(Chunk.indexing_run_id == run.id)) is None
        assert session.get(RetrievalHit, hit_id) is None
