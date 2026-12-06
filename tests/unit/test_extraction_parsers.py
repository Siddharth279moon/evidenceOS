from __future__ import annotations

from pathlib import Path

import pytest

from evidenceos.extraction.docx import DOCXParser
from evidenceos.extraction.errors import ExtractionCancelled, ExtractionError
from evidenceos.extraction.ir import ExtractionKind, QualityState
from evidenceos.extraction.limits import ExtractionLimits
from evidenceos.extraction.ocr import OCRResult
from evidenceos.extraction.pdf import PDFParser

FIXTURES = Path(__file__).parents[1] / "fixtures" / "p05"


class FakeOCR:
    def __init__(self) -> None:
        self.calls = 0

    def extract(self, _image: object, language: str = "eng") -> OCRResult:
        assert language == "eng"
        self.calls += 1
        return OCRResult("SCANNED EVIDENCE PRESSURE 42 BAR", 0.91, QualityState.HIGH, "fake/1")


def test_native_pdf_preserves_text_table_and_coordinates_without_ocr() -> None:
    ocr = FakeOCR()
    result = PDFParser(ExtractionLimits(), ocr).parse(FIXTURES / "native-text-table.pdf")  # type: ignore[arg-type]
    assert result.pages[0].method is ExtractionKind.NATIVE
    assert "42 bar" in result.pages[0].selected_text
    assert result.pages[0].blocks[0].bbox is not None
    assert result.pages[0].tables[0].cells[0].row == 0
    assert result.pages[0].tables[0].cells[0].column == 0
    assert ocr.calls == 0


def test_scanned_pdf_triggers_bounded_ocr_and_records_reason() -> None:
    ocr = FakeOCR()
    result = PDFParser(ExtractionLimits(), ocr).parse(FIXTURES / "scanned.pdf")  # type: ignore[arg-type]
    page = result.pages[0]
    assert page.method is ExtractionKind.OCR
    assert page.ocr_reason == "insufficient_native_text_with_page_image"
    assert page.ocr_confidence == pytest.approx(0.91)
    assert ocr.calls == 1


def test_ocr_budget_is_mandatory() -> None:
    with pytest.raises(ExtractionError, match="page budget") as caught:
        PDFParser(ExtractionLimits(max_ocr_pages=0), FakeOCR()).parse(FIXTURES / "scanned.pdf")  # type: ignore[arg-type]
    assert caught.value.code == "OCR_PAGE_BUDGET"


def test_docx_preserves_heading_list_table_and_structural_provenance() -> None:
    result = DOCXParser(ExtractionLimits()).parse(FIXTURES / "lists-and-table.docx")
    assert sum(block.kind.value == "list_item" for block in result.blocks) == 2
    assert result.blocks[1].section_path == ("System requirements",)
    assert any(cell.text == "42 bar" for cell in result.tables[0].cells)
    assert any(cell.column_span == 2 for cell in result.tables[0].cells)
    assert result.tables[0].structural_path is not None


@pytest.mark.parametrize(
    ("name", "code"), [("malformed.pdf", "PDF_MALFORMED"), ("encrypted.pdf", "PDF_ENCRYPTED")]
)
def test_bad_pdf_failures_are_visible(name: str, code: str) -> None:
    with pytest.raises(ExtractionError) as caught:
        PDFParser(ExtractionLimits(), FakeOCR()).parse(FIXTURES / name)  # type: ignore[arg-type]
    assert caught.value.code == code


def test_canonical_hash_is_deterministic() -> None:
    parser = DOCXParser(ExtractionLimits())
    first = parser.parse(FIXTURES / "lists-and-table.docx")
    second = parser.parse(FIXTURES / "lists-and-table.docx")
    assert first.canonical_hash() == second.canonical_hash()


def test_cancellation_is_checked_between_pages() -> None:
    with pytest.raises(ExtractionCancelled):
        PDFParser(ExtractionLimits(), FakeOCR()).parse(
            FIXTURES / "native-text-table.pdf",
            lambda: True,  # type: ignore[arg-type]
        )
