from pathlib import Path
from runpy import run_path

import pytest

_source = run_path(str(Path("scripts/p12_load.py")))
Bounds, percentile = _source["Bounds"], _source["percentile"]


def test_load_bounds_are_enforced() -> None:
    Bounds().validate()
    for bad in (
        Bounds(samples_per_level=31),
        Bounds(max_concurrency=5),
        Bounds(uploads=4),
        Bounds(deadline_seconds=181),
    ):
        with pytest.raises(ValueError):
            bad.validate()


def test_percentile_uses_observed_samples() -> None:
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.95) == pytest.approx(3.85)
