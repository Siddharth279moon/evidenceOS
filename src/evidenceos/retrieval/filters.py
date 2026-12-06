from __future__ import annotations

import hashlib
import json
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from evidenceos.domain.enums import DocumentRole


class PageRange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    start: int = Field(ge=1, le=100_000)
    end: int = Field(ge=1, le=100_000)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end < self.start:
            raise ValueError("page range end must be at least start")
        if self.end - self.start > 999:
            raise ValueError("page range may span at most 1000 pages")
        return self


class RetrievalFilters(BaseModel):
    """Closed, bounded filter language. Tenant/project scope is deliberately absent."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    document_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=100)
    document_version_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=100)
    document_roles: list[DocumentRole] | None = Field(default=None, min_length=1, max_length=5)
    page_numbers: list[int] | None = Field(default=None, min_length=1, max_length=100)
    page_range: PageRange | None = None
    section_path: list[str] | None = Field(default=None, min_length=1, max_length=20)
    extraction_methods: list[Literal["native", "ocr"]] | None = Field(
        default=None, min_length=1, max_length=2
    )
    quality_states: list[Literal["high", "medium", "low", "unknown"]] | None = Field(
        default=None, min_length=1, max_length=4
    )
    language: Literal["en"] | None = None

    @field_validator("document_ids", "document_version_ids", "document_roles", "page_numbers")
    @classmethod
    def unique_lists(cls, value: list[object] | None) -> list[object] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("duplicate filter values are not allowed")
        return value

    @field_validator("section_path")
    @classmethod
    def valid_section(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item.strip() for item in value]
        if any(not item or len(item) > 200 for item in cleaned):
            raise ValueError("section elements must contain 1 to 200 characters")
        return cleaned

    @field_validator("page_numbers")
    @classmethod
    def valid_pages(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and any(page < 1 or page > 100_000 for page in value):
            raise ValueError("page numbers must be between 1 and 100000")
        return value

    @model_validator(mode="after")
    def compatible(self) -> Self:
        if self.page_numbers is not None and self.page_range is not None:
            raise ValueError("page_numbers and page_range are mutually exclusive")
        return self

    def canonical(self) -> dict[str, object]:
        return self.model_dump(mode="json", exclude_none=True)

    def digest(self) -> str:
        payload = json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()


class InvalidRetrievalFilter(ValueError):
    pass
