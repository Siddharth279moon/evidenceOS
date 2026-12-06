from decimal import Decimal
from pathlib import Path
from runpy import run_path

import pytest

scenario = run_path(str(Path("scripts/p12_cost.py")))["scenario"]


def test_hypothetical_cost_arithmetic() -> None:
    report = scenario(
        requests=10_000,
        calls_per_request=Decimal("0.25"),
        input_tokens_per_call=2000,
        output_tokens_per_call=400,
        input_usd_per_million=Decimal("1"),
        output_usd_per_million=Decimal("4"),
        infrastructure_usd=Decimal("100"),
    )
    assert report["provider_calls"] == "2500.00"
    assert report["input_usd"] == "5.00"
    assert report["output_usd"] == "4.00"
    assert report["total_usd"] == "109.00"
    assert report["status"] == "hypothetical_scenario"


def test_negative_assumptions_rejected() -> None:
    with pytest.raises(ValueError, match="nonnegative"):
        scenario(
            requests=-1,
            calls_per_request=Decimal(1),
            input_tokens_per_call=1,
            output_tokens_per_call=1,
            input_usd_per_million=Decimal(1),
            output_usd_per_million=Decimal(1),
            infrastructure_usd=Decimal(1),
        )
