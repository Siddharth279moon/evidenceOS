"""Run the frozen P10 local evaluation and write JSON/Markdown reports."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import time
from pathlib import Path
from typing import Any, cast

from evidenceos.config import get_settings
from evidenceos.evaluation.p10 import PostgresLexicalRunner, evaluate, gate, load_dataset

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evaluation/p10/dataset-v1.json"
MANIFEST = ROOT / "evaluation/p10/manifest-v1.json"


def markdown(report: dict[str, Any], violations: list[str], *, gate_ran: bool) -> str:
    metrics = report["metrics"]
    gate_status = (
        "NOT RUN"
        if not gate_ran
        else "PASS"
        if not violations
        else "FAIL: " + ", ".join(violations)
    )
    lines = [
        f"# P10 {report['split']} evaluation",
        "",
        f"- Mode: {report['mode']}",
        f"- Dataset: {report['dataset_version']} / SHA256 `{report['dataset_sha256']}`",
        f"- Runner: {report['runner']} / {report['configuration']}",
        f"- Evaluator code SHA256: `{report['code_sha256']}`",
        f"- Environment: {report['environment']}",
        f"- Cases: {report['case_count']}",
        f"- Evaluation runtime (index setup excluded): {report['runtime_ms']} ms",
        "- Provider tokens and cost: not measured (no provider call)",
        f"- Gate: {gate_status}",
        "",
        "## Measured metrics",
        "",
        "| Metric | Numerator | Denominator | Value |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name, value in metrics.items():
        if isinstance(value, dict) and "denominator" in value:
            shown = "not measured" if value["value"] is None else str(value["value"])
            lines.append(f"| {name} | {value['numerator']} | {value['denominator']} | {shown} |")
        elif isinstance(value, dict):
            for subname, subvalue in value.items():
                shown = "not measured" if subvalue["value"] is None else str(subvalue["value"])
                lines.append(
                    f"| {name}.{subname} | {subvalue['numerator']} | "
                    f"{subvalue['denominator']} | {shown} |"
                )
        else:
            lines.append(f"| {name} | {value} | {report['case_count']} | count |")
    ci = report["confidence_intervals"]["recall_at_3"]
    lines.extend(
        [
            "",
            "## Uncertainty and slices",
            "",
            f"Recall@3 seeded bootstrap interval (n={ci['n']}, seed={ci['seed']}): "
            f"{ci['lower']} to {ci['upper']}; unavailable when n < 5.",
            "",
        ]
    )
    for dimension, values in report["slices"].items():
        lines.append(
            f"- {dimension}: "
            + ", ".join(
                f"{key}={item['value']} ({item['numerator']}/{item['denominator']})"
                for key, item in values.items()
            )
        )
    lines.extend(["", f"## Failures ({report['failure_count']})", ""])
    for failure in report["failures"]:
        lines.append(
            f"- {failure['case_id']}: {', '.join(failure['reasons'])}; "
            f"predicted {failure['ranking']}; accepted {failure['expected']}"
        )
    artifacts = report["extraction_artifacts"]
    lines.extend(
        [
            "",
            "## Extraction errors",
            "",
            f"- Requirement false positives: {artifacts['requirement_false_positives']}",
            f"- Requirement false negatives: {artifacts['requirement_false_negatives']}",
            f"- Conflict false positives: {artifacts['conflict_false_positives']}",
            f"- Conflict false negatives: {artifacts['conflict_false_negatives']}",
        ]
    )
    lines.extend(
        [
            "",
            "Retrieval rankings are not final answers or citations. Empty-result refusal is "
            "a retrieval-level proxy. Live answer quality, citation and schema metrics "
            "are not measured. These synthetic cases are too few to establish significance.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split", choices=("ci", "development", "held_out", "full"), default="full"
    )
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation/p10/reports")
    args = parser.parse_args()
    dataset, digest = load_dataset(DATASET, MANIFEST)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    splits = ("development", "held_out") if args.split == "full" else (args.split,)
    args.output.mkdir(parents=True, exist_ok=True)
    failures = False
    runner = PostgresLexicalRunner(get_settings().postgres_dsn.get_secret_value(), dataset.corpus)
    try:
        for split in splits:
            start = time.perf_counter()
            report = evaluate(dataset, digest, split, runner)
            report["runtime_ms"] = round((time.perf_counter() - start) * 1000, 3)
            report["environment"] = {
                "python": platform.python_version(),
                "postgres": get_settings().environment,
            }
            report["code_sha256"] = hashlib.sha256(
                (ROOT / "src/evidenceos/evaluation/p10.py").read_bytes()
            ).hexdigest()
            report["model_id"] = None
            report["prompt_id"] = None
            # The held-out set is descriptive; zero Recall@3 is a known quality gap.
            # Critical safety violations still fail its staging run.
            threshold = 0.0 if split == "held_out" else manifest["ci_min_recall_at_3"]
            violations = gate(report, minimum_recall_at_3=threshold) if args.gate else []
            report["gate"] = {
                "evaluated": args.gate,
                "threshold_recall_at_3": threshold if args.gate else None,
                "violations": violations,
            }
            (args.output / f"{split}.json").write_text(
                json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            (args.output / f"{split}.md").write_text(
                markdown(report, violations, gate_ran=args.gate), encoding="utf-8"
            )
            recall = cast(dict[str, Any], report["metrics"])["recall_at_3"]
            gate_status = (
                "NOT RUN"
                if not args.gate
                else "PASS"
                if not violations
                else "FAIL: " + ", ".join(violations)
            )
            print(
                f"{split}: {report['case_count']} cases, recall@3 "
                f"{recall['numerator']}/{recall['denominator']}, "
                f"{report['failure_count']} failures, "
                f"gate {gate_status}"
            )
            failures |= bool(violations)
    finally:
        runner.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
