from __future__ import annotations

import importlib.metadata
from collections.abc import Callable
from pathlib import Path

import pdfplumber
import pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfplumber.utils.exceptions import PdfminerException

from evidenceos.extraction.errors import ExtractionCancelled, ExtractionError
from evidenceos.extraction.ir import (
    BlockIR,
    BlockKind,
    BoundingBox,
    CellIR,
    DocumentIR,
    ExtractionKind,
    PageIR,
    QualityState,
    TableIR,
)
from evidenceos.extraction.limits import ExtractionLimits
from evidenceos.extraction.ocr import TesseractOCR


def _version() -> str:
    return f"pdfplumber/{importlib.metadata.version('pdfplumber')}"


class PDFParser:
    def __init__(self, limits: ExtractionLimits, ocr: TesseractOCR) -> None:
        self.limits = limits
        self.ocr = ocr

    def parse(self, path: Path, cancelled: Callable[[], bool] = lambda: False) -> DocumentIR:
        pages: list[PageIR] = []
        ocr_pages = 0
        ocr_pixels = 0
        try:
            with pdfplumber.open(path) as document:
                if len(document.pages) > self.limits.max_pdf_pages:
                    raise ExtractionError("PDF_PAGE_BUDGET", "PDF page budget exceeded")
                render_document: pdfium.PdfDocument | None = None
                for index, page in enumerate(document.pages):
                    if cancelled():
                        raise ExtractionCancelled
                    page_number = index + 1
                    words = page.extract_words() or []
                    native = page.extract_text(layout=False) or ""
                    meaningful = (
                        len(native.strip()) >= self.limits.native_text_min_chars
                        and len(native.split()) >= self.limits.native_text_min_words
                    )
                    method = ExtractionKind.NATIVE
                    selected = native
                    confidence = None
                    quality = QualityState.HIGH if meaningful else QualityState.LOW
                    reason = None
                    parser_version = _version()
                    warnings: list[str] = []
                    if not meaningful and page.images:
                        if ocr_pages >= self.limits.max_ocr_pages:
                            raise ExtractionError("OCR_PAGE_BUDGET", "OCR page budget exceeded")
                        if render_document is None:
                            render_document = pdfium.PdfDocument(str(path))
                        bitmap = render_document[index].render(scale=2)
                        image = bitmap.to_pil()
                        pixels = image.width * image.height
                        if ocr_pixels + pixels > self.limits.max_ocr_total_pixels:
                            raise ExtractionError(
                                "OCR_TOTAL_PIXEL_BUDGET", "OCR total pixel budget exceeded"
                            )
                        result = self.ocr.extract(image)
                        ocr_pages += 1
                        ocr_pixels += pixels
                        selected = result.text
                        confidence = result.confidence
                        quality = result.quality
                        method = ExtractionKind.OCR
                        reason = "insufficient_native_text_with_page_image"
                        parser_version = f"{_version()};{result.engine_version}"
                        if not selected.strip():
                            warnings.append("ocr_returned_no_text")
                    elif not meaningful:
                        warnings.append("insufficient_native_text_without_scan_signal")
                    blocks = tuple(
                        BlockIR(
                            order=order,
                            kind=BlockKind.TEXT,
                            text=str(word["text"]),
                            original_text=str(word["text"]),
                            source_locator=f"page:{page_number}:word:{order}",
                            method=ExtractionKind.NATIVE,
                            parser_version=_version(),
                            page_number=page_number,
                            bbox=BoundingBox(
                                float(word["x0"]),
                                float(word["top"]),
                                float(word["x1"]),
                                float(word["bottom"]),
                            ),
                            quality=QualityState.HIGH,
                        )
                        for order, word in enumerate(words)
                    )
                    if method is ExtractionKind.OCR:
                        blocks = (
                            (
                                BlockIR(
                                    order=0,
                                    kind=BlockKind.TEXT,
                                    text=selected,
                                    original_text=selected,
                                    source_locator=f"page:{page_number}:ocr",
                                    method=method,
                                    parser_version=parser_version,
                                    page_number=page_number,
                                    confidence=confidence,
                                    quality=quality,
                                ),
                            )
                            if selected
                            else ()
                        )
                    tables = self._tables(page, page_number)
                    pages.append(
                        PageIR(
                            page_number,
                            float(page.width),
                            float(page.height),
                            int(page.rotation or 0),
                            native,
                            selected,
                            method,
                            parser_version,
                            blocks,
                            tables,
                            reason,
                            confidence,
                            quality,
                            tuple(warnings),
                        )
                    )
                if render_document is not None:
                    render_document.close()
        except PDFPasswordIncorrect as exc:
            raise ExtractionError("PDF_ENCRYPTED", "Encrypted PDF is not supported") from exc
        except PdfminerException as exc:
            if any(isinstance(value, PDFPasswordIncorrect) for value in exc.args):
                raise ExtractionError("PDF_ENCRYPTED", "Encrypted PDF is not supported") from exc
            raise ExtractionError("PDF_MALFORMED", "PDF parsing failed") from exc
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError("PDF_MALFORMED", "PDF parsing failed") from exc
        document_warnings = tuple(w for page in pages for w in page.warnings)
        return DocumentIR(
            "application/pdf",
            "pdfplumber",
            _version(),
            tuple(pages),
            warnings=document_warnings,
            metrics={"pages": len(pages), "ocr_pages": ocr_pages, "ocr_pixels": ocr_pixels},
        )

    def _tables(self, page: object, page_number: int) -> tuple[TableIR, ...]:
        extracted = page.extract_tables()  # type: ignore[attr-defined]
        if len(extracted) > self.limits.max_tables:
            raise ExtractionError("TABLE_BUDGET", "Table budget exceeded")
        tables: list[TableIR] = []
        for table_index, rows in enumerate(extracted):
            cells = tuple(
                CellIR(r, c, value or "")
                for r, row in enumerate(rows)
                for c, value in enumerate(row)
            )
            if len(cells) > self.limits.max_cells_per_table:
                raise ExtractionError("TABLE_CELL_BUDGET", "Table cell budget exceeded")
            rendered = "\n".join(" | ".join(value or "" for value in row) for row in rows)
            tables.append(
                TableIR(
                    table_index,
                    f"page:{page_number}:table:{table_index}",
                    cells,
                    rendered,
                    page_number=page_number,
                    parser_version=_version(),
                )
            )
        return tuple(tables)
