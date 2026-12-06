from __future__ import annotations

import csv
import io
import subprocess
from dataclasses import dataclass

from PIL import Image

from evidenceos.extraction.errors import ExtractionError
from evidenceos.extraction.ir import QualityState
from evidenceos.extraction.limits import ExtractionLimits


@dataclass(frozen=True)
class OCRResult:
    text: str
    confidence: float | None
    quality: QualityState
    engine_version: str


class TesseractOCR:
    def __init__(self, limits: ExtractionLimits, executable: str = "tesseract") -> None:
        self.limits = limits
        self.executable = executable

    def extract(self, image: Image.Image, language: str = "eng") -> OCRResult:
        pixels = image.width * image.height
        if pixels > self.limits.max_ocr_pixels_per_page:
            raise ExtractionError("OCR_PAGE_PIXEL_BUDGET", "OCR page pixel budget exceeded")
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        try:
            completed = subprocess.run(
                [self.executable, "stdin", "stdout", "-l", language, "tsv"],
                input=stream.getvalue(),
                capture_output=True,
                timeout=self.limits.ocr_timeout_seconds,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            code = (
                "OCR_TIMEOUT" if isinstance(exc, subprocess.TimeoutExpired) else "OCR_UNAVAILABLE"
            )
            raise ExtractionError(code, "OCR dependency unavailable", retryable=True) from exc
        if completed.returncode != 0:
            raise ExtractionError("OCR_FAILED", "OCR processing failed")
        rows = csv.DictReader(
            io.StringIO(completed.stdout.decode("utf-8", errors="replace")), delimiter="\t"
        )
        words: list[str] = []
        confidences: list[float] = []
        for row in rows:
            word = (row.get("text") or "").strip()
            if not word:
                continue
            words.append(word)
            try:
                confidence = float(row.get("conf", "-1"))
            except ValueError:
                continue
            if confidence >= 0:
                confidences.append(confidence / 100.0)
        mean = sum(confidences) / len(confidences) if confidences else None
        quality = QualityState.HIGH if mean is not None and mean >= 0.85 else QualityState.MEDIUM
        if mean is None or mean < 0.60:
            quality = QualityState.LOW
        return OCRResult(" ".join(words), mean, quality, self.version())

    def version(self) -> str:
        try:
            result = subprocess.run(
                [self.executable, "--version"],
                capture_output=True,
                timeout=5,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "tesseract-unavailable"
        first = result.stdout.decode("utf-8", errors="replace").splitlines()
        return first[0][:100] if first else "tesseract-unknown"
