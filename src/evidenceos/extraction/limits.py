from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExtractionLimits:
    max_source_bytes: int = 25 * 1024 * 1024
    max_pdf_pages: int = 500
    max_docx_blocks: int = 20_000
    max_tables: int = 2_000
    max_cells_per_table: int = 50_000
    max_ocr_pages: int = 50
    max_ocr_pixels_per_page: int = 20_000_000
    max_ocr_total_pixels: int = 250_000_000
    ocr_timeout_seconds: int = 30
    native_text_min_chars: int = 24
    native_text_min_words: int = 4
