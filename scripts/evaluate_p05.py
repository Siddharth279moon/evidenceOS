from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from evidenceos.extraction.ir import BlockKind
from evidenceos.extraction.limits import ExtractionLimits
from evidenceos.extraction.parser import DocumentParser

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "p05"


def evaluate() -> dict[str, Any]:
    expected = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
    parser = DocumentParser(ExtractionLimits())
    cases: list[dict[str, Any]] = []
    for name, criteria in expected.items():
        media_type = (
            "application/pdf"
            if name.endswith(".pdf")
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        result = parser.parse(FIXTURES / name, media_type)
        all_text = "\n".join(
            [page.selected_text for page in result.pages] + [block.text for block in result.blocks]
        )
        table_count = sum(len(page.tables) for page in result.pages) + len(result.tables)
        measurements = {
            "pages": len(result.pages),
            "ocr_pages": sum(page.method.value == "ocr" for page in result.pages),
            "tables": table_count,
            "list_items": sum(block.kind is BlockKind.LIST_ITEM for block in result.blocks),
            "contains": str(criteria["contains"]).casefold() in all_text.casefold(),
        }
        passed = measurements["contains"] and all(
            measurements[key] >= value
            for key, value in criteria.items()
            if key in {"pages", "ocr_pages", "tables", "list_items"}
        )
        if "tables_min" in criteria:
            passed = passed and table_count >= criteria["tables_min"]
        cases.append({"fixture": name, "passed": passed, "measurements": measurements})
    passed_count = sum(case["passed"] for case in cases)
    return {
        "suite": "p05-golden-extraction",
        "passed": passed_count,
        "total": len(cases),
        "pass_rate": passed_count / len(cases),
        "cases": cases,
    }


def main() -> None:
    arguments = argparse.ArgumentParser()
    arguments.add_argument("--output", type=Path)
    values = arguments.parse_args()
    report = evaluate()
    rendered = json.dumps(report, indent=2) + "\n"
    if values.output is None:
        print(rendered, end="")
    else:
        values.output.parent.mkdir(parents=True, exist_ok=True)
        values.output.write_text(rendered, encoding="utf-8")
    if report["pass_rate"] != 1.0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
