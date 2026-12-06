from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Protocol
from uuid import UUID


class TokenCounter(Protocol):
    def count(self, text: str) -> int: ...


@dataclass(frozen=True)
class ChunkingConfig:
    target_tokens: int = 320
    maximum_tokens: int = 448
    minimum_useful_tokens: int = 8
    overlap_tokens: int = 32
    maximum_context_tokens: int = 48
    table_rows_per_chunk: int = 20
    maximum_chunks_per_document: int = 10_000

    def __post_init__(self) -> None:
        if not (0 < self.target_tokens <= self.maximum_tokens < 512):
            raise ValueError("token limits must be positive and below the model limit")
        if not (0 <= self.overlap_tokens < self.maximum_tokens):
            raise ValueError("overlap must be smaller than the maximum")
        if self.maximum_context_tokens < 0 or self.table_rows_per_chunk < 1:
            raise ValueError("invalid context or table limit")

    @property
    def fingerprint(self) -> str:
        raw = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class SourceBlock:
    id: UUID
    order: int
    kind: str
    text: str
    source_locator: str
    extraction_method: str
    quality_state: str
    page_id: UUID | None = None
    page_number: int | None = None
    structural_path: str | None = None
    section_path: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceCell:
    id: UUID
    row: int
    column: int
    text: str


@dataclass(frozen=True)
class SourceTable:
    id: UUID
    order: int
    rendered_text: str
    source_locator: str
    cells: tuple[SourceCell, ...]
    page_id: UUID | None = None
    page_number: int | None = None
    structural_path: str | None = None
    section_path: tuple[str, ...] = ()


@dataclass(frozen=True)
class BlockSpan:
    block_id: UUID
    source_order: int
    source_start: int
    source_end: int
    chunk_start: int
    chunk_end: int
    source_locator: str
    section_path: tuple[str, ...]
    extraction_method: str


@dataclass(frozen=True)
class CellSpan:
    cell_id: UUID
    source_order: int
    source_start: int
    source_end: int
    chunk_start: int
    chunk_end: int


@dataclass(frozen=True)
class TableSpan:
    table_id: UUID
    source_order: int
    first_row: int
    last_row: int
    chunk_start: int
    chunk_end: int
    source_locator: str
    section_path: tuple[str, ...]
    header_repeated: bool
    cells: tuple[CellSpan, ...]


@dataclass(frozen=True)
class ChunkDraft:
    index: int
    evidence_text: str
    context_prefix: str | None
    embedding_text: str
    evidence_tokens: int
    context_tokens: int
    content_sha256: str
    page_id: UUID | None
    page_number: int | None
    structural_path: str | None
    section_path: tuple[str, ...]
    extraction_method: str
    quality_state: str
    block_spans: tuple[BlockSpan, ...] = ()
    table_span: TableSpan | None = None


class WhitespaceTokenCounter:
    def count(self, text: str) -> int:
        return len(re.findall(r"\S+", text))


class StructureAwareChunker:
    name = "evidenceos-structure-aware"
    version = "1.0.0"

    def __init__(self, tokenizer: TokenCounter, config: ChunkingConfig | None = None) -> None:
        self.tokenizer = tokenizer
        self.config = config or ChunkingConfig()

    def chunk(
        self, blocks: list[SourceBlock], tables: list[SourceTable] | None = None
    ) -> list[ChunkDraft]:
        drafts: list[ChunkDraft] = []
        group: list[SourceBlock] = []
        for block in sorted(blocks, key=lambda item: item.order):
            if not block.text.strip():
                continue
            if block.kind == "heading":
                drafts.extend(self._flush(group, len(drafts)))
                group = []
                continue
            if group and not self._compatible(group[-1], block):
                drafts.extend(self._flush(group, len(drafts)))
                group = []
            group.append(block)
            if (
                self.tokenizer.count("\n".join(item.text for item in group))
                >= self.config.target_tokens
            ):
                drafts.extend(self._flush(group, len(drafts)))
                group = []
        drafts.extend(self._flush(group, len(drafts)))
        for table in sorted(tables or [], key=lambda item: item.order):
            drafts.extend(self._table_chunks(table, len(drafts)))
        if len(drafts) > self.config.maximum_chunks_per_document:
            raise ValueError("maximum chunks per document exceeded")
        return [self._reindex(draft, index) for index, draft in enumerate(drafts)]

    def canonical_hash(self, drafts: list[ChunkDraft]) -> str:
        payload = [
            {
                "index": value.index,
                "evidence_text": value.evidence_text,
                "context_prefix": value.context_prefix,
                "content_sha256": value.content_sha256,
                "block_spans": [asdict(span) for span in value.block_spans],
                "table_span": asdict(value.table_span) if value.table_span else None,
            }
            for value in drafts
        ]
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    def _compatible(self, left: SourceBlock, right: SourceBlock) -> bool:
        return (
            left.page_id == right.page_id
            and left.page_number == right.page_number
            and left.structural_path == right.structural_path
            and left.section_path == right.section_path
            and left.kind == right.kind
            and left.extraction_method == right.extraction_method
        )

    def _flush(self, blocks: list[SourceBlock], start_index: int) -> list[ChunkDraft]:
        if not blocks:
            return []
        if len(blocks) == 1 and self.tokenizer.count(blocks[0].text) > self.config.maximum_tokens:
            return self._split_block(blocks[0], start_index)
        text = "\n".join(item.text.strip() for item in blocks)
        if self.tokenizer.count(text) > self.config.maximum_tokens:
            midpoint = max(1, len(blocks) // 2)
            left = self._flush(blocks[:midpoint], start_index)
            return left + self._flush(blocks[midpoint:], start_index + len(left))
        spans: list[BlockSpan] = []
        cursor = 0
        for source_order, block in enumerate(blocks):
            value = block.text.strip()
            spans.append(
                BlockSpan(
                    block.id,
                    source_order,
                    0,
                    len(value),
                    cursor,
                    cursor + len(value),
                    block.source_locator,
                    block.section_path,
                    block.extraction_method,
                )
            )
            cursor += len(value) + 1
        return [self._draft(start_index, text, blocks[0], tuple(spans))]

    def _split_block(self, block: SourceBlock, start_index: int) -> list[ChunkDraft]:
        # Prefer paragraph, then sentence boundaries; token windows are the final fallback.
        units = [value.strip() for value in re.split(r"\n\s*\n", block.text) if value.strip()]
        if len(units) == 1:
            units = [
                value.strip() for value in re.split(r"(?<=[.!?])\s+", block.text) if value.strip()
            ]
        if any(self.tokenizer.count(value) > self.config.maximum_tokens for value in units):
            words = list(re.finditer(r"\S+", block.text))
            step = self.config.maximum_tokens - self.config.overlap_tokens
            result: list[ChunkDraft] = []
            for offset in range(0, len(words), step):
                window = words[offset : offset + self.config.maximum_tokens]
                if not window:
                    break
                start, end = window[0].start(), window[-1].end()
                text = block.text[start:end]
                span = BlockSpan(
                    block.id,
                    0,
                    start,
                    end,
                    0,
                    len(text),
                    block.source_locator,
                    block.section_path,
                    block.extraction_method,
                )
                result.append(self._draft(start_index + len(result), text, block, (span,)))
                if offset + self.config.maximum_tokens >= len(words):
                    break
            return result
        result = []
        current: list[str] = []
        for unit in units:
            candidate = " ".join([*current, unit])
            if current and self.tokenizer.count(candidate) > self.config.maximum_tokens:
                result.append(self._unit_draft(block, " ".join(current), start_index + len(result)))
                current = []
            current.append(unit)
        if current:
            result.append(self._unit_draft(block, " ".join(current), start_index + len(result)))
        return result

    def _unit_draft(self, block: SourceBlock, text: str, index: int) -> ChunkDraft:
        start = block.text.find(text)
        start = max(start, 0)
        span = BlockSpan(
            block.id,
            0,
            start,
            start + len(text),
            0,
            len(text),
            block.source_locator,
            block.section_path,
            block.extraction_method,
        )
        return self._draft(index, text, block, (span,))

    def _table_chunks(self, table: SourceTable, start_index: int) -> list[ChunkDraft]:
        rows = sorted({cell.row for cell in table.cells})
        if not rows:
            return []
        header = self._render_row(table.cells, rows[0])
        chunks: list[ChunkDraft] = []
        for offset in range(0, len(rows), self.config.table_rows_per_chunk):
            selected = rows[offset : offset + self.config.table_rows_per_chunk]
            repeated = offset > 0
            rendered = [self._render_row(table.cells, row) for row in selected]
            evidence = "\n".join(rendered)
            if self.tokenizer.count(evidence) > self.config.maximum_tokens:
                raise ValueError("table row exceeds maximum token limit")
            cell_spans: list[CellSpan] = []
            cursor = 0
            source_order = 0
            for row in selected:
                for cell in sorted(
                    (c for c in table.cells if c.row == row), key=lambda c: c.column
                ):
                    location = evidence.find(cell.text, cursor)
                    location = max(location, 0)
                    cell_spans.append(
                        CellSpan(
                            cell.id,
                            source_order,
                            0,
                            len(cell.text),
                            location,
                            location + len(cell.text),
                        )
                    )
                    source_order += 1
                cursor = len(evidence)
            context_values = (*table.section_path, header) if repeated else table.section_path
            context = self._context(context_values)
            embedding = f"{context}\n{evidence}" if context else evidence
            chunks.append(
                ChunkDraft(
                    start_index + len(chunks),
                    evidence,
                    context,
                    embedding,
                    self.tokenizer.count(evidence),
                    self.tokenizer.count(context or ""),
                    hashlib.sha256(evidence.encode()).hexdigest(),
                    table.page_id,
                    table.page_number,
                    table.structural_path,
                    table.section_path,
                    "native",
                    "unknown",
                    table_span=TableSpan(
                        table.id,
                        0,
                        selected[0],
                        selected[-1],
                        0,
                        len(evidence),
                        table.source_locator,
                        table.section_path,
                        repeated,
                        tuple(cell_spans),
                    ),
                )
            )
        return chunks

    @staticmethod
    def _render_row(cells: tuple[SourceCell, ...], row: int) -> str:
        return " | ".join(
            cell.text for cell in sorted((c for c in cells if c.row == row), key=lambda c: c.column)
        )

    def _context(self, section_path: tuple[str, ...]) -> str | None:
        if not section_path:
            return None
        words = " > ".join(section_path).split()
        return " ".join(words[: self.config.maximum_context_tokens])

    def _draft(
        self, index: int, text: str, block: SourceBlock, spans: tuple[BlockSpan, ...]
    ) -> ChunkDraft:
        context = self._context(block.section_path)
        embedding = f"{context}\n{text}" if context else text
        if (
            self.tokenizer.count(embedding)
            > self.config.maximum_tokens + self.config.maximum_context_tokens
        ):
            raise ValueError("embedding input exceeds configured maximum")
        return ChunkDraft(
            index,
            text,
            context,
            embedding,
            self.tokenizer.count(text),
            self.tokenizer.count(context or ""),
            hashlib.sha256(text.encode()).hexdigest(),
            block.page_id,
            block.page_number,
            block.structural_path,
            block.section_path,
            block.extraction_method,
            block.quality_state,
            spans,
        )

    @staticmethod
    def _reindex(value: ChunkDraft, index: int) -> ChunkDraft:
        return ChunkDraft(
            index,
            value.evidence_text,
            value.context_prefix,
            value.embedding_text,
            value.evidence_tokens,
            value.context_tokens,
            value.content_sha256,
            value.page_id,
            value.page_number,
            value.structural_path,
            value.section_path,
            value.extraction_method,
            value.quality_state,
            value.block_spans,
            value.table_span,
        )
