from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from evidenceos.extraction.schemas import ReprocessResponse, TableDetailResponse, TableResponse
from evidenceos.intake.services import IntakeService
from evidenceos.persistence.models import (
    ExtractedTable,
    ExtractedTableCell,
    ExtractionBlock,
    ExtractionValidationReport,
    IngestionJob,
    Page,
)
from evidenceos.security.context import AuthenticatedPrincipal
from evidenceos.security.errors import ResourceNotFound


class ExtractionQueryService:
    def __init__(self, factory: sessionmaker[Session], intake: IntakeService) -> None:
        self.factory = factory
        self.intake = intake

    def _version(
        self, principal: AuthenticatedPrincipal, version_id: UUID, request_id: str
    ) -> None:
        self.intake.get_version(principal, version_id, request_id=request_id)

    def report(
        self, principal: AuthenticatedPrincipal, version_id: UUID, request_id: str
    ) -> ExtractionValidationReport:
        self._version(principal, version_id, request_id)
        with self.factory() as session:
            value = session.scalar(
                select(ExtractionValidationReport)
                .where(ExtractionValidationReport.document_version_id == version_id)
                .order_by(ExtractionValidationReport.created_at.desc())
            )
            if value is None:
                raise ResourceNotFound
            return value

    def pages(
        self,
        principal: AuthenticatedPrincipal,
        version_id: UUID,
        request_id: str,
        offset: int,
        limit: int,
    ) -> list[Page]:
        self._version(principal, version_id, request_id)
        with self.factory() as session:
            return list(
                session.scalars(
                    select(Page)
                    .where(Page.document_version_id == version_id)
                    .order_by(Page.page_number)
                    .offset(offset)
                    .limit(limit)
                )
            )

    def blocks(
        self,
        principal: AuthenticatedPrincipal,
        version_id: UUID,
        request_id: str,
        offset: int,
        limit: int,
    ) -> list[ExtractionBlock]:
        self._version(principal, version_id, request_id)
        with self.factory() as session:
            return list(
                session.scalars(
                    select(ExtractionBlock)
                    .where(ExtractionBlock.document_version_id == version_id)
                    .order_by(
                        ExtractionBlock.page_number.nullslast(),
                        ExtractionBlock.structural_path,
                        ExtractionBlock.block_order,
                    )
                    .offset(offset)
                    .limit(limit)
                )
            )

    def tables(
        self,
        principal: AuthenticatedPrincipal,
        version_id: UUID,
        request_id: str,
        offset: int,
        limit: int,
    ) -> list[ExtractedTable]:
        self._version(principal, version_id, request_id)
        with self.factory() as session:
            return list(
                session.scalars(
                    select(ExtractedTable)
                    .where(ExtractedTable.document_version_id == version_id)
                    .order_by(
                        ExtractedTable.page_number.nullslast(),
                        ExtractedTable.structural_path,
                        ExtractedTable.table_order,
                    )
                    .offset(offset)
                    .limit(limit)
                )
            )

    def table(
        self, principal: AuthenticatedPrincipal, version_id: UUID, table_id: UUID, request_id: str
    ) -> TableDetailResponse:
        self._version(principal, version_id, request_id)
        with self.factory() as session:
            table = session.scalar(
                select(ExtractedTable).where(
                    ExtractedTable.id == table_id, ExtractedTable.document_version_id == version_id
                )
            )
            if table is None:
                raise ResourceNotFound
            cells = list(
                session.scalars(
                    select(ExtractedTableCell)
                    .where(ExtractedTableCell.table_id == table.id)
                    .order_by(ExtractedTableCell.row_index, ExtractedTableCell.column_index)
                )
            )
            payload = TableResponse.model_validate(table).model_dump()
            payload["cells"] = cells
            return TableDetailResponse.model_validate(payload)

    def reprocess(
        self, principal: AuthenticatedPrincipal, version_id: UUID, request_id: str
    ) -> ReprocessResponse:
        self._version(principal, version_id, request_id)
        with self.factory() as session:
            job_id = session.scalar(
                select(IngestionJob.id).where(IngestionJob.document_version_id == version_id)
            )
        if job_id is None:
            raise ResourceNotFound
        job = self.intake.retry_job(principal, job_id, request_id=request_id)
        return ReprocessResponse(ingestion_job_id=job.id, status=job.status)
