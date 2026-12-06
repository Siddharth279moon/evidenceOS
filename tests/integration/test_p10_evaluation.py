"""P10 real PostgreSQL lexical runner and project isolation."""

from pathlib import Path

import pytest

from evidenceos.config import get_settings
from evidenceos.evaluation.p10 import PostgresLexicalRunner, load_dataset


@pytest.mark.integration
def test_postgres_lexical_runner_filters_project_before_ranking() -> None:
    root = Path(__file__).resolve().parents[2]
    data, _ = load_dataset(
        root / "evaluation/p10/dataset-v1.json", root / "evaluation/p10/manifest-v1.json"
    )
    runner = PostgresLexicalRunner(get_settings().postgres_dsn.get_secret_value(), data.corpus)
    try:
        assert runner.predict("current pump maximum pressure", "alpha").ranking[0] == "e02"
        assert runner.predict("private serial number", "alpha").ranking == ()
        assert runner.predict("private serial number", "beta").ranking == ("e09",)
    finally:
        runner.close()
