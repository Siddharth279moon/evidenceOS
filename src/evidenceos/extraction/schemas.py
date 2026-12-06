from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from evidenceos.domain.enums import ProcessingStatus


class ExtractionReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    extraction_run_id: UUID
    parsed_pages: int
    failed_pages: int
    ocr_pages: int
    table_count: int
    block_count: int
    empty_sections: int
    warnings_json: list[str]
    metrics_json: dict[str, Any]
    terminal_error_code: str | None
    created_at: datetime


class PageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_version_id: UUID
    page_number: int
    text: str
    native_text: str
    extraction_method: str
    parser_version: str
    width: float | None
    height: float | None
    rotation: int
    ocr_reason: str | None
    ocr_confidence: float | None
    quality_state: str
    warnings_json: list[str]


class BlockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_version_id: UUID
    page_number: int | None
    structural_path: str | None
    source_locator: str
    block_order: int
    block_kind: str
    text: str
    original_text: str
    section_path_json: list[str]
    extraction_method: str
    parser_version: str
    bbox_json: dict[str, float] | None
    confidence: float | None
    quality_state: str
    warnings_json: list[str]


class TableCellResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    row_index: int
    column_index: int
    row_span: int
    column_span: int
    text: str
    bbox_json: dict[str, float] | None


class TableResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_version_id: UUID
    page_number: int | None
    structural_path: str | None
    source_locator: str
    table_order: int
    rendered_text: str
    section_path_json: list[str]
    parser_version: str
    bbox_json: dict[str, float] | None
    warnings_json: list[str]


class TableDetailResponse(TableResponse):
    cells: list[TableCellResponse]


class ReprocessResponse(BaseModel):
    ingestion_job_id: UUID
    status: ProcessingStatus
