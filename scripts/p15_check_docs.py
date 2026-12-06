"""Check release-facing local Markdown links and claimed retrieval numbers."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = (
    ROOT / "README.md",
    ROOT / "docs/p15-local-demo.md",
    ROOT / "docs/p15-publication-audit.md",
    ROOT / "docs/p15-portfolio.md",
    ROOT / "docs/p15-retrieval-comparison.md",
    ROOT / "docs/p15-release-record.md",
    ROOT / "docs/decisions/ADR-0009-zero-cost-portfolio-release.md",
)
LINK = re.compile(r"!?(?:\[[^]]*\])\(([^)]+)\)")


def main() -> None:
    failures: list[str] = []
    for document in DOCUMENTS:
        source = document.read_text(encoding="utf-8")
        for raw in LINK.findall(source):
            target = raw.split("#", 1)[0].strip("<>")
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (document.parent / unquote(target)).resolve()
            if not resolved.is_relative_to(ROOT) or not resolved.exists():
                failures.append(f"{document.relative_to(ROOT)}: {raw}")
    readme = DOCUMENTS[0].read_text(encoding="utf-8")
    comparison = (ROOT / "docs/p15-retrieval-comparison.md").read_text(encoding="utf-8")
    portfolio = (ROOT / "docs/p15-portfolio.md").read_text(encoding="utf-8")
    release_record = (ROOT / "docs/p15-release-record.md").read_text(encoding="utf-8")
    reported = {"lexical": "0/7", "dense": "6.5/7", "fused_reranked": "7/7"}
    for mode, figure in reported.items():
        report = json.loads(
            (ROOT / f"evaluation/p15/reports/held_out-{mode}.json").read_text(encoding="utf-8")
        )
        recall = report["metrics"]["recall_at_3"]
        actual = f"{recall['numerator']:g}/{recall['denominator']}"
        if actual != figure:
            failures.append(f"{mode} frozen report differs from {figure}: {actual}")
        if any(
            figure not in document for document in (readme, comparison, portfolio, release_record)
        ):
            failures.append(f"{mode} result missing from release-facing claims")
        if mode != "lexical" and report["metrics"]["refusal_recall"]["numerator"] != 0:
            failures.append(f"{mode} unanswerable retrieval result changed")
        for field in ("citation_precision", "citation_recall", "live_cost", "schema_validity"):
            if report["metrics"][field]["value"] is not None:
                failures.append(f"{mode} has a newly measured {field} that needs claim review")
    original = json.loads(
        (ROOT / "evaluation/p10/reports/held_out.json").read_text(encoding="utf-8")
    )
    original_recall = original["metrics"]["recall_at_3"]
    if original_recall["numerator"] != 0 or original_recall["denominator"] != 7:
        failures.append("original P10 lexical held-out result changed")
    for claim in ("Dense is the answer API default", "13 high"):
        for name, source in (("README", readme), ("release record", release_record)):
            if claim not in source:
                failures.append(f"{name} is missing claim: {claim}")
    if failures:
        raise SystemExit("Documentation check failed:\n" + "\n".join(failures))
    print(f"Documentation links and frozen-report claims verified in {len(DOCUMENTS)} files")


if __name__ == "__main__":
    main()
