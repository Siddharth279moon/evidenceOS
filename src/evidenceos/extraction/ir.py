from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class SourceKind(StrEnum):
    PDF_PAGE = "pdf_page"
    DOCX_BLOCK = "docx_block"


class ExtractionKind(StrEnum):
    NATIVE = "native"
    OCR = "ocr"


class BlockKind(StrEnum):
    TEXT = "text"
    HEADING = "heading"
    LIST_ITEM = "list_item"
    TABLE = "table"


class QualityState(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class BoundingBox:
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True)
class CellIR:
    row: int
    column: int
    text: str
    row_span: int = 1
    column_span: int = 1
    bbox: BoundingBox | None = None


@dataclass(frozen=True)
class TableIR:
    order: int
    source_locator: str
    cells: tuple[CellIR, ...]
    rendered_text: str
    page_number: int | None = None
    structural_path: str | None = None
    section_path: tuple[str, ...] = ()
    bbox: BoundingBox | None = None
    parser_version: str = "unknown"
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class BlockIR:
    order: int
    kind: BlockKind
    text: str
    original_text: str
    source_locator: str
    method: ExtractionKind
    parser_version: str
    page_number: int | None = None
    structural_path: str | None = None
    section_path: tuple[str, ...] = ()
    bbox: BoundingBox | None = None
    confidence: float | None = None
    quality: QualityState = QualityState.UNKNOWN
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class PageIR:
    page_number: int
    width: float
    height: float
    rotation: int
    native_text: str
    selected_text: str
    method: ExtractionKind
    parser_version: str
    blocks: tuple[BlockIR, ...]
    tables: tuple[TableIR, ...] = ()
    ocr_reason: str | None = None
    ocr_confidence: float | None = None
    quality: QualityState = QualityState.UNKNOWN
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocumentIR:
    media_type: str
    parser_name: str
    parser_version: str
    pages: tuple[PageIR, ...] = ()
    blocks: tuple[BlockIR, ...] = ()
    tables: tuple[TableIR, ...] = ()
    warnings: tuple[str, ...] = ()
    metrics: dict[str, int | float | str] = field(default_factory=dict)

    def canonical_hash(self) -> str:
        payload: dict[str, Any] = asdict(self)
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
