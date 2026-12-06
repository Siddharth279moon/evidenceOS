from __future__ import annotations

import hashlib
import json
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.config import Settings
from evidenceos.domain.enums import (
    AuditOutcome,
    IngestionErrorCategory,
    ProcessingStatus,
    SecurityAction,
)
from evidenceos.extraction.errors import ExtractionCancelled, ExtractionError
from evidenceos.extraction.ir import BlockIR, BoundingBox, DocumentIR, PageIR, TableIR
from evidenceos.extraction.limits import ExtractionLimits
from evidenceos.extraction.parser import DocumentParser
from evidenceos.indexing.service import enqueue_indexing_for_extraction, invalidate_indexes
from evidenceos.intake.storage import ObjectStorage, ObjectStorageError
from evidenceos.observability import measured
from evidenceos.persistence.models import (
    DocumentVersion,
    ExtractedTable,
    ExtractedTableCell,
    ExtractionBlock,
    ExtractionRun,
    ExtractionValidationReport,
    IngestionJob,
    Page,
)
from evidenceos.persistence.security_repositories import SecurityRepository
from evidenceos.persistence.session import unit_of_work


def limits_from_settings(settings: Settings) -> ExtractionLimits:
    return ExtractionLimits(
        max_source_bytes=settings.upload_max_bytes,
        max_pdf_pages=settings.extraction_max_pdf_pages,
        max_docx_blocks=settings.extraction_max_docx_blocks,
        max_tables=settings.extraction_max_tables,
        max_cells_per_table=settings.extraction_max_cells_per_table,
        max_ocr_pages=settings.extraction_max_ocr_pages,
        max_ocr_pixels_per_page=settings.extraction_max_ocr_pixels_per_page,
        max_ocr_total_pixels=settings.extraction_max_ocr_total_pixels,
        ocr_timeout_seconds=settings.extraction_ocr_timeout_seconds,
        native_text_min_chars=settings.extraction_native_text_min_chars,
        native_text_min_words=settings.extraction_native_text_min_words,
    )


class ExtractionProcessor:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        storage: ObjectStorage,
        parser: DocumentParser | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.storage = storage
        self.limits = limits_from_settings(settings)
        self.parser = parser or DocumentParser(self.limits)
        self.configuration_fingerprint = hashlib.sha256(
            json.dumps(asdict(self.limits), sort_keys=True).encode()
        ).hexdigest()

    @measured("ingestion")
    def process(self, job_id: UUID) -> str:
        run_id = uuid4()
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            if job is None or job.status == ProcessingStatus.CANCELLED:
                return "ignored"
            if job.status == ProcessingStatus.RUNNING:
                existing_run_id = session.scalar(
                    select(ExtractionRun.id)
                    .where(
                        ExtractionRun.document_version_id == job.document_version_id,
                        ExtractionRun.status == ProcessingStatus.RUNNING,
                    )
                    .order_by(ExtractionRun.created_at.desc())
                )
                if existing_run_id is None:
                    return "duplicate"
                run_id = existing_run_id
            elif job.status != ProcessingStatus.QUEUED:
                return "duplicate"
            elif job.attempt_count >= job.max_attempts:
                self._fail_job(
                    session, job, "RETRY_EXHAUSTED", IngestionErrorCategory.PERMANENT_PROCESSING
                )
                return "failed"
            else:
                job.status = ProcessingStatus.RUNNING
                job.attempt_count += 1
                job.started_at = datetime.now(UTC)
                version = session.get(DocumentVersion, job.document_version_id)
                assert version is not None
                version.processing_status = ProcessingStatus.RUNNING
                session.add(
                    ExtractionRun(
                        id=run_id,
                        organization_id=job.organization_id,
                        project_id=job.project_id,
                        document_version_id=version.id,
                        status=ProcessingStatus.RUNNING,
                        active=False,
                        parser_name="pending",
                        parser_version="pending",
                        configuration_fingerprint=self.configuration_fingerprint,
                        source_checksum_sha256=version.checksum_sha256,
                        started_at=job.started_at,
                    )
                )

        try:
            ir = self._load_and_parse(job_id)
        except ExtractionCancelled:
            self._finish_cancelled(job_id, run_id)
            return "cancelled"
        except ExtractionError as exc:
            if exc.retryable:
                raise ObjectStorageError("transient extraction dependency failure") from exc
            self._finish_failed(job_id, run_id, exc.code)
            return "failed"
        try:
            return self._persist(job_id, run_id, ir)
        except SQLAlchemyError:
            self._finish_failed(job_id, run_id, "PERSISTENCE_FAILED")
            return "failed"

    @measured("parsing")
    def _load_and_parse(self, job_id: UUID) -> DocumentIR:
        with self.factory() as session:
            job = session.get(IngestionJob, job_id)
            if job is None:
                raise ExtractionCancelled
            version = session.get(DocumentVersion, job.document_version_id)
            if version is None:
                raise ExtractionCancelled
            metadata = self.storage.inspect(version.storage_key)
            if (
                metadata.byte_size != version.byte_size
                or metadata.checksum_sha256 != version.checksum_sha256
            ):
                raise ExtractionError(
                    "OBJECT_INTEGRITY_MISMATCH", "Stored object integrity mismatch"
                )
            content = self.storage.read_bytes(version.storage_key, self.limits.max_source_bytes)
            if hashlib.sha256(content).hexdigest() != version.checksum_sha256:
                raise ExtractionError("OBJECT_CONTENT_MISMATCH", "Stored object content mismatch")
            media_type = version.media_type
        suffix = ".pdf" if media_type == "application/pdf" else ".docx"
        with tempfile.TemporaryDirectory(prefix="evidenceos-extract-") as directory:
            path = Path(directory) / f"source{suffix}"
            path.write_bytes(content)
            return self.parser.parse(path, media_type, lambda: self._cancelled(job_id))

    def _cancelled(self, job_id: UUID) -> bool:
        with self.factory() as session:
            status = session.scalar(select(IngestionJob.status).where(IngestionJob.id == job_id))
        return status is None or status == ProcessingStatus.CANCELLED

    @measured("persistence")
    def _persist(self, job_id: UUID, run_id: UUID, ir: DocumentIR) -> str:
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            if job is None:
                return "deleted"
            run = session.get(ExtractionRun, run_id)
            if run is None:
                return "deleted"
            if job.status == ProcessingStatus.CANCELLED:
                run.status = ProcessingStatus.CANCELLED
                run.completed_at = datetime.now(UTC)
                return "cancelled"
            if job.status != ProcessingStatus.RUNNING:
                return "duplicate"
            version = session.get(DocumentVersion, job.document_version_id)
            assert version is not None
            evidence_count = sum(bool(page.selected_text.strip()) for page in ir.pages) + sum(
                bool(block.text.strip()) for block in ir.blocks
            )
            if evidence_count == 0:
                now = datetime.now(UTC)
                run.status = ProcessingStatus.FAILED
                run.parser_name = ir.parser_name
                run.parser_version = ir.parser_version
                run.canonical_hash = ir.canonical_hash()
                run.completed_at = now
                run.error_code = "NO_USABLE_EVIDENCE"
                session.add(
                    ExtractionValidationReport(
                        organization_id=job.organization_id,
                        project_id=job.project_id,
                        document_version_id=version.id,
                        extraction_run_id=run.id,
                        parsed_pages=len(ir.pages),
                        failed_pages=0,
                        ocr_pages=sum(page.method.value == "ocr" for page in ir.pages),
                        table_count=sum(len(page.tables) for page in ir.pages) + len(ir.tables),
                        block_count=sum(len(page.blocks) for page in ir.pages) + len(ir.blocks),
                        empty_sections=sum(not block.text.strip() for block in ir.blocks),
                        warnings_json=list(ir.warnings),
                        metrics_json=ir.metrics,
                        terminal_error_code="NO_USABLE_EVIDENCE",
                    )
                )
                self._fail_job(
                    session,
                    job,
                    "NO_USABLE_EVIDENCE",
                    IngestionErrorCategory.PERMANENT_PROCESSING,
                )
                return "failed"
            previous = session.scalar(
                select(ExtractionRun)
                .where(
                    ExtractionRun.document_version_id == version.id, ExtractionRun.active.is_(True)
                )
                .with_for_update()
            )
            if previous is not None:
                invalidate_indexes(session, previous.id)
            session.execute(
                delete(ExtractionBlock).where(ExtractionBlock.document_version_id == version.id)
            )
            session.execute(
                delete(ExtractedTable).where(ExtractedTable.document_version_id == version.id)
            )
            session.execute(delete(Page).where(Page.document_version_id == version.id))
            page_ids: dict[int, UUID] = {}
            for page in ir.pages:
                page_id = uuid4()
                page_ids[page.page_number] = page_id
                session.add(self._page_model(job, run_id, page_id, page))
            session.flush()
            for page in ir.pages:
                for block in page.blocks:
                    session.add(self._block_model(job, run_id, page_ids[page.page_number], block))
                for table in page.tables:
                    self._add_table(session, job, run_id, page_ids[page.page_number], table)
            for block in ir.blocks:
                session.add(self._block_model(job, run_id, None, block))
            for table in ir.tables:
                self._add_table(session, job, run_id, None, table)
            warnings = list(ir.warnings)
            review = any(page.quality.value == "low" or page.warnings for page in ir.pages)
            status = ProcessingStatus.NEEDS_REVIEW if review else ProcessingStatus.READY
            now = datetime.now(UTC)
            if previous is not None and previous.id != run.id:
                previous.active = False
                previous.superseded_at = now
                session.flush()
            run.active = True
            run.status = status
            run.parser_name = ir.parser_name
            run.parser_version = ir.parser_version
            run.canonical_hash = ir.canonical_hash()
            run.completed_at = now
            enqueue_indexing_for_extraction(session, run)
            session.add(
                ExtractionValidationReport(
                    organization_id=job.organization_id,
                    project_id=job.project_id,
                    document_version_id=version.id,
                    extraction_run_id=run.id,
                    parsed_pages=len(ir.pages),
                    failed_pages=0,
                    ocr_pages=sum(page.method.value == "ocr" for page in ir.pages),
                    table_count=sum(len(page.tables) for page in ir.pages) + len(ir.tables),
                    block_count=sum(len(page.blocks) for page in ir.pages) + len(ir.blocks),
                    empty_sections=sum(not block.text.strip() for block in ir.blocks),
                    warnings_json=warnings,
                    metrics_json=ir.metrics,
                )
            )
            job.status = status
            job.error_category = None
            job.error_code = None
            job.error_message = None
            job.completed_at = now
            version.processing_status = status
            SecurityRepository(session).append_audit(
                organization_id=job.organization_id,
                project_id=job.project_id,
                action=SecurityAction.EXTRACTION_COMPLETED,
                outcome=AuditOutcome.SUCCESS,
                reason_code=status.value,
                request_id=f"worker:{job.id}",
                resource_type="extraction_run",
                resource_id=run.id,
                metadata={
                    "pages": len(ir.pages),
                    "tables": sum(len(page.tables) for page in ir.pages) + len(ir.tables),
                    "ocr_pages": sum(page.method.value == "ocr" for page in ir.pages),
                },
            )
            return status.value

    @staticmethod
    def _page_model(job: IngestionJob, run_id: UUID, page_id: UUID, page: PageIR) -> Page:
        return Page(
            id=page_id,
            organization_id=job.organization_id,
            project_id=job.project_id,
            document_version_id=job.document_version_id,
            extraction_run_id=run_id,
            page_number=page.page_number,
            text=page.selected_text,
            native_text=page.native_text,
            extraction_method=page.method.value,
            parser_version=page.parser_version,
            width=page.width,
            height=page.height,
            rotation=page.rotation,
            ocr_reason=page.ocr_reason,
            ocr_confidence=page.ocr_confidence,
            quality_state=page.quality.value,
            warnings_json=list(page.warnings),
            metadata_json={},
        )

    @staticmethod
    def _bbox(value: BoundingBox | None) -> dict[str, float] | None:
        return asdict(value) if value is not None else None

    def _block_model(
        self, job: IngestionJob, run_id: UUID, page_id: UUID | None, block: BlockIR
    ) -> ExtractionBlock:
        return ExtractionBlock(
            organization_id=job.organization_id,
            project_id=job.project_id,
            document_version_id=job.document_version_id,
            extraction_run_id=run_id,
            page_id=page_id,
            page_number=block.page_number,
            structural_path=block.structural_path,
            source_locator=block.source_locator,
            block_order=block.order,
            block_kind=block.kind.value,
            text=block.text,
            original_text=block.original_text,
            section_path_json=list(block.section_path),
            extraction_method=block.method.value,
            parser_version=block.parser_version,
            bbox_json=self._bbox(block.bbox),
            confidence=block.confidence,
            quality_state=block.quality.value,
            warnings_json=list(block.warnings),
        )

    def _add_table(
        self,
        session: Session,
        job: IngestionJob,
        run_id: UUID,
        page_id: UUID | None,
        table: TableIR,
    ) -> None:
        table_id = uuid4()
        session.add(
            ExtractedTable(
                id=table_id,
                organization_id=job.organization_id,
                project_id=job.project_id,
                document_version_id=job.document_version_id,
                extraction_run_id=run_id,
                page_id=page_id,
                page_number=table.page_number,
                structural_path=table.structural_path,
                source_locator=table.source_locator,
                table_order=table.order,
                rendered_text=table.rendered_text,
                section_path_json=list(table.section_path),
                parser_version=table.parser_version,
                bbox_json=self._bbox(table.bbox),
                warnings_json=list(table.warnings),
            )
        )
        for cell in table.cells:
            session.add(
                ExtractedTableCell(
                    organization_id=job.organization_id,
                    project_id=job.project_id,
                    table_id=table_id,
                    row_index=cell.row,
                    column_index=cell.column,
                    row_span=cell.row_span,
                    column_span=cell.column_span,
                    text=cell.text,
                    bbox_json=self._bbox(cell.bbox),
                )
            )

    def _finish_failed(self, job_id: UUID, run_id: UUID, code: str) -> None:
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            run = session.get(ExtractionRun, run_id)
            if job is None or run is None or job.status == ProcessingStatus.CANCELLED:
                return
            run.status = ProcessingStatus.FAILED
            run.error_code = code
            run.completed_at = datetime.now(UTC)
            session.add(
                ExtractionValidationReport(
                    organization_id=job.organization_id,
                    project_id=job.project_id,
                    document_version_id=job.document_version_id,
                    extraction_run_id=run.id,
                    terminal_error_code=code,
                )
            )
            category = (
                IngestionErrorCategory.TRANSIENT_DEPENDENCY
                if code in {"OCR_UNAVAILABLE", "OCR_TIMEOUT"}
                else IngestionErrorCategory.PERMANENT_PROCESSING
            )
            self._fail_job(session, job, code, category)

    def _finish_cancelled(self, job_id: UUID, run_id: UUID) -> None:
        with unit_of_work(self.factory) as session:
            run = session.get(ExtractionRun, run_id)
            if run is not None:
                run.status = ProcessingStatus.CANCELLED
                run.completed_at = datetime.now(UTC)

    @staticmethod
    def _fail_job(
        session: Session, job: IngestionJob, code: str, category: IngestionErrorCategory
    ) -> None:
        now = datetime.now(UTC)
        job.status = ProcessingStatus.FAILED
        job.error_category = category
        job.error_code = code
        job.error_message = "Document extraction could not be completed"
        job.completed_at = now
        version = session.get(DocumentVersion, job.document_version_id)
        assert version is not None
        version.processing_status = ProcessingStatus.FAILED
        SecurityRepository(session).append_audit(
            organization_id=job.organization_id,
            project_id=job.project_id,
            action=SecurityAction.INGESTION_TERMINAL_FAILURE,
            outcome=AuditOutcome.FAILURE,
            reason_code=code.casefold()[:100],
            request_id=f"worker:{job.id}",
            resource_type="ingestion_job",
            resource_id=job.id,
            metadata={"error_code": code},
        )

    def fail_dependency(self, job_id: UUID, category: IngestionErrorCategory, code: str) -> None:
        with unit_of_work(self.factory) as session:
            job = session.scalar(
                select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
            )
            if job is not None and job.status in {
                ProcessingStatus.QUEUED,
                ProcessingStatus.RUNNING,
            }:
                run = session.scalar(
                    select(ExtractionRun)
                    .where(
                        ExtractionRun.document_version_id == job.document_version_id,
                        ExtractionRun.status == ProcessingStatus.RUNNING,
                    )
                    .order_by(ExtractionRun.created_at.desc())
                )
                if run is not None:
                    run.status = ProcessingStatus.FAILED
                    run.error_code = code
                    run.completed_at = datetime.now(UTC)
                    session.add(
                        ExtractionValidationReport(
                            organization_id=job.organization_id,
                            project_id=job.project_id,
                            document_version_id=job.document_version_id,
                            extraction_run_id=run.id,
                            terminal_error_code=code,
                        )
                    )
                self._fail_job(session, job, code, category)
