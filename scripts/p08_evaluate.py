from __future__ import annotations

import argparse
import json
from pathlib import Path

from evidenceos.evaluation.p08 import canonical_hash, development_ablations, evaluate, load_dataset


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the deterministic P08 contract evaluation")
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/p08/dataset-v1.json"))
    parser.add_argument("--output", type=Path, default=Path("evaluation/p08/results"))
    args = parser.parse_args()
    dataset = load_dataset(args.dataset)
    args.output.mkdir(parents=True, exist_ok=True)
    dataset_hash = canonical_hash(args.dataset)
    reports = {
        "development.json": evaluate(dataset, "development"),
        "held-out.json": evaluate(dataset, "held_out"),
        "development-ablations.json": development_ablations(dataset),
    }
    for filename, report in reports.items():
        payload = {
            "dataset_sha256": dataset_hash,
            "dataset_schema": dataset.schema_version,
            "frozen": dataset.frozen,
            **report,
        }
        (args.output / filename).write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(
        json.dumps(
            {
                "dataset_sha256": dataset_hash,
                "development_cases": sum(case.split == "development" for case in dataset.cases),
                "held_out_cases": sum(case.split == "held_out" for case in dataset.cases),
                "reports": sorted(reports),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
