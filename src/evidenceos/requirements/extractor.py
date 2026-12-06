"""Conservative explicit-statement extraction from immutable P05 text."""

from __future__ import annotations

import re
from dataclasses import dataclass

STATEMENT = re.compile(r"[^.!?\n]{0,950}\b(?:must|shall)\b[^.!?\n]{0,950}[.!?]?", re.IGNORECASE)
QUANTITY = re.compile(r"(?<!\w)(\d+(?:\.\d+)?)\s*(kPa|MPa|bar|Pa|mm|cm|m|ms|s|min)\b")


@dataclass(frozen=True)
class Candidate:
    text: str
    start: int
    end: int
    subject: str
    value: str | None
    unit: str | None
    ambiguous: bool


def extract_candidates(text: str, *, limit: int = 100) -> tuple[Candidate, ...]:
    """Return only exact bounded source spans; multiple quantities need human review."""
    result: list[Candidate] = []
    for match in STATEMENT.finditer(text):
        statement = match.group().strip()
        if not statement or len(statement) > 1000:
            continue
        start = match.start() + len(match.group()) - len(match.group().lstrip())
        end = start + len(statement)
        modal = re.search(r"\b(?:must|shall)\b", statement, re.IGNORECASE)
        if modal is None:
            continue
        subject = statement[: modal.start()].strip(" ,;:")
        if not subject:
            continue
        quantities = list(QUANTITY.finditer(statement))
        quantity = quantities[0] if len(quantities) == 1 else None
        result.append(
            Candidate(
                statement,
                start,
                end,
                subject[:500],
                quantity.group(1) if quantity else None,
                quantity.group(2) if quantity else None,
                len(quantities) > 1,
            )
        )
        if len(result) >= limit:
            break
    return tuple(result)
