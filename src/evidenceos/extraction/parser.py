from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from evidenceos.extraction.docx import DOCXParser
from evidenceos.extraction.errors import ExtractionError
from evidenceos.extraction.ir import DocumentIR
from evidenceos.extraction.limits import ExtractionLimits
from evidenceos.extraction.ocr import TesseractOCR
from evidenceos.extraction.pdf import PDFParser


class DocumentParser:
    def __init__(self, limits: ExtractionLimits, ocr: TesseractOCR | None = None) -> None:
        self.limits = limits
        self.ocr = ocr or TesseractOCR(limits)

    def parse(
        self, path: Path, media_type: str, cancelled: Callable[[], bool] = lambda: False
    ) -> DocumentIR:
        if path.stat().st_size > self.limits.max_source_bytes:
            raise ExtractionError("SOURCE_SIZE_BUDGET", "Source size budget exceeded")
        if media_type == "application/pdf":
            return PDFParser(self.limits, self.ocr).parse(path, cancelled)
        if media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            return DOCXParser(self.limits).parse(path, cancelled)
        raise ExtractionError("UNSUPPORTED_MEDIA_TYPE", "Document type is not supported")
