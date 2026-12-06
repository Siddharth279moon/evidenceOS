from __future__ import annotations

import importlib.metadata
from collections.abc import Callable, Iterator
from pathlib import Path

from docx import Document
from docx.document import Document as DocumentObject
from docx.table import Table
from docx.text.paragraph import Paragraph

from evidenceos.extraction.errors import ExtractionCancelled, ExtractionError
from evidenceos.extraction.ir import (
    BlockIR,
    BlockKind,
    CellIR,
    DocumentIR,
    ExtractionKind,
    QualityState,
    TableIR,
)
from evidenceos.extraction.limits import ExtractionLimits


def _version() -> str:
    return f"python-docx/{importlib.metadata.version('python-docx')}"


def _blocks(document: DocumentObject) -> Iterator[Paragraph | Table]:
    for child in document.element.body.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, document)
        elif child.tag.endswith("}tbl"):
            yield Table(child, document)


class DOCXParser:
    def __init__(self, limits: ExtractionLimits) -> None:
        self.limits = limits

    def parse(self, path: Path, cancelled: Callable[[], bool] = lambda: False) -> DocumentIR:
        try:
            document = Document(str(path))
        except Exception as exc:
            raise ExtractionError("DOCX_MALFORMED", "DOCX parsing failed") from exc
        output: list[BlockIR] = []
        tables: list[TableIR] = []
        headings: list[str] = []
        for order, item in enumerate(_blocks(document)):
            if cancelled():
                raise ExtractionCancelled
            if order >= self.limits.max_docx_blocks:
                raise ExtractionError("DOCX_BLOCK_BUDGET", "DOCX block budget exceeded")
            path_value = f"body/{order}"
            if isinstance(item, Paragraph):
                text = item.text
                style = item.style.name if item.style is not None else ""
                kind = BlockKind.TEXT
                if style.startswith("Heading"):
                    kind = BlockKind.HEADING
                    try:
                        level = max(1, int(style.rsplit(" ", 1)[-1]))
                    except ValueError:
                        level = 1
                    headings[level - 1 :] = [text]
                elif style.startswith("List") or (
                    item._p.pPr is not None and item._p.pPr.numPr is not None
                ):
                    kind = BlockKind.LIST_ITEM
                output.append(
                    BlockIR(
                        order,
                        kind,
                        text,
                        text,
                        path_value,
                        ExtractionKind.NATIVE,
                        _version(),
                        structural_path=path_value,
                        section_path=tuple(headings),
                        quality=QualityState.HIGH,
                    )
                )
            else:
                if len(tables) >= self.limits.max_tables:
                    raise ExtractionError("TABLE_BUDGET", "Table budget exceeded")
                cells = self._table_cells(item)
                if len(cells) > self.limits.max_cells_per_table:
                    raise ExtractionError("TABLE_CELL_BUDGET", "Table cell budget exceeded")
                rendered = "\n".join(
                    " | ".join(cell.text for cell in row.cells) for row in item.rows
                )
                tables.append(
                    TableIR(
                        len(tables),
                        path_value,
                        cells,
                        rendered,
                        structural_path=path_value,
                        section_path=tuple(headings),
                        parser_version=_version(),
                    )
                )
                output.append(
                    BlockIR(
                        order,
                        BlockKind.TABLE,
                        rendered,
                        rendered,
                        path_value,
                        ExtractionKind.NATIVE,
                        _version(),
                        structural_path=path_value,
                        section_path=tuple(headings),
                        quality=QualityState.HIGH,
                    )
                )
        warnings = ("docx_has_no_stable_page_coordinates",)
        return DocumentIR(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "python-docx",
            _version(),
            blocks=tuple(output),
            tables=tuple(tables),
            warnings=warnings,
            metrics={"blocks": len(output), "tables": len(tables)},
        )

    @staticmethod
    def _table_cells(table: Table) -> tuple[CellIR, ...]:
        positions: dict[object, list[tuple[int, int, str]]] = {}
        for row_index, row in enumerate(table.rows):
            for column_index, cell in enumerate(row.cells):
                positions.setdefault(cell._tc, []).append((row_index, column_index, cell.text))
        output: list[CellIR] = []
        for values in positions.values():
            rows = {value[0] for value in values}
            columns = {value[1] for value in values}
            first = min(values)
            output.append(
                CellIR(
                    min(rows),
                    min(columns),
                    first[2],
                    row_span=max(rows) - min(rows) + 1,
                    column_span=max(columns) - min(columns) + 1,
                )
            )
        return tuple(sorted(output, key=lambda cell: (cell.row, cell.column)))
