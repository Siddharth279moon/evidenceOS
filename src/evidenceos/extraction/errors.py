from __future__ import annotations


class ExtractionError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message
        self.retryable = retryable


class ExtractionCancelled(ExtractionError):
    def __init__(self) -> None:
        super().__init__("EXTRACTION_CANCELLED", "Extraction was cancelled")
