from __future__ import annotations

import subprocess

import pytest
from PIL import Image

from evidenceos.extraction.errors import ExtractionError
from evidenceos.extraction.limits import ExtractionLimits
from evidenceos.extraction.ocr import TesseractOCR


def test_tesseract_invocation_is_shell_free_and_confidence_is_retained(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {"calls": []}
    tsv = (
        b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
        b"left\ttop\twidth\theight\tconf\ttext\n"
        b"5\t1\t1\t1\t1\t1\t0\t0\t10\t10\t92\tEvidence\n"
    )

    def run(arguments: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        calls = captured["calls"]
        assert isinstance(calls, list)
        calls.append(arguments)
        captured.update(kwargs)
        return subprocess.CompletedProcess(arguments, 0, stdout=tsv, stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    result = TesseractOCR(ExtractionLimits()).extract(Image.new("RGB", (100, 100), "white"))
    assert result.text == "Evidence"
    assert result.confidence == pytest.approx(0.92)
    assert captured["shell"] is False
    assert captured["calls"][0] == ["tesseract", "stdin", "stdout", "-l", "eng", "tsv"]


@pytest.mark.parametrize(
    "failure", [FileNotFoundError(), subprocess.TimeoutExpired("tesseract", 1)]
)
def test_ocr_dependency_outages_are_safe_retryable_errors(
    monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    def run(*_arguments: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise failure

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ExtractionError) as caught:
        TesseractOCR(ExtractionLimits()).extract(Image.new("RGB", (100, 100), "white"))
    assert caught.value.retryable is True
    assert caught.value.code in {"OCR_UNAVAILABLE", "OCR_TIMEOUT"}


def test_ocr_pixel_budget_rejects_before_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: pytest.fail("must not run"))
    with pytest.raises(ExtractionError) as caught:
        TesseractOCR(ExtractionLimits(max_ocr_pixels_per_page=100)).extract(
            Image.new("RGB", (11, 10), "white")
        )
    assert caught.value.code == "OCR_PAGE_PIXEL_BUDGET"
