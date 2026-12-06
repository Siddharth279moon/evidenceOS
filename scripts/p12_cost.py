"""Hypothetical monthly USD cost scenarios; no provider price or bill is measured."""

from __future__ import annotations

import argparse
import json
from decimal import Decimal


def scenario(
    *,
    requests: int,
    calls_per_request: Decimal,
    input_tokens_per_call: int,
    output_tokens_per_call: int,
    input_usd_per_million: Decimal,
    output_usd_per_million: Decimal,
    infrastructure_usd: Decimal,
) -> dict[str, str]:
    if requests < 0 or input_tokens_per_call < 0 or output_tokens_per_call < 0:
        raise ValueError("counts must be nonnegative")
    if (
        min(calls_per_request, input_usd_per_million, output_usd_per_million, infrastructure_usd)
        < 0
    ):
        raise ValueError("assumptions must be nonnegative")
    calls = Decimal(requests) * calls_per_request
    input_cost = calls * Decimal(input_tokens_per_call) * input_usd_per_million / 1_000_000
    output_cost = calls * Decimal(output_tokens_per_call) * output_usd_per_million / 1_000_000
    return {
        "currency": "USD",
        "status": "hypothetical_scenario",
        "requests": str(requests),
        "provider_calls": str(calls),
        "input_tokens": str(calls * input_tokens_per_call),
        "output_tokens": str(calls * output_tokens_per_call),
        "input_usd": str(input_cost),
        "output_usd": str(output_cost),
        "infrastructure_usd": str(infrastructure_usd),
        "total_usd": str(input_cost + output_cost + infrastructure_usd),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=10_000)
    parser.add_argument("--calls-per-request", type=Decimal, default=Decimal("0.25"))
    parser.add_argument("--input-tokens", type=int, default=2000)
    parser.add_argument("--output-tokens", type=int, default=400)
    parser.add_argument("--input-usd-per-million", type=Decimal, default=Decimal("1"))
    parser.add_argument("--output-usd-per-million", type=Decimal, default=Decimal("4"))
    parser.add_argument("--infrastructure-usd", type=Decimal, default=Decimal("100"))
    args = parser.parse_args()
    print(
        json.dumps(
            scenario(
                requests=args.requests,
                calls_per_request=args.calls_per_request,
                input_tokens_per_call=args.input_tokens,
                output_tokens_per_call=args.output_tokens,
                input_usd_per_million=args.input_usd_per_million,
                output_usd_per_million=args.output_usd_per_million,
                infrastructure_usd=args.infrastructure_usd,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
