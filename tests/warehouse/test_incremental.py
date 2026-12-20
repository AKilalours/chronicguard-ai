"""Incremental marts equal a full rebuild, also after repeats, crashes, late records and corrections. docs/decisions.md, entry 15."""

from concurrent.futures import ProcessPoolExecutor
from datetime import date

import pytest

from src.warehouse import check_incremental as check

NAMES = [n for n in check.SCENARIOS if n != "normal days"]          # normal days are part of the others


@pytest.fixture(scope="module")
def steps(busy):
    with ProcessPoolExecutor(5) as pool:
        return dict(zip(NAMES, pool.map(check.run, NAMES, [busy.folder] * len(NAMES), [date(2026, 10, 5)] * len(NAMES))))


@pytest.mark.parametrize("name", [n for n in NAMES if n != "control"])
def test_same_as_a_full_rebuild_and_repeats_add_nothing(steps, name):
    assert steps[name] and not [s for s in steps[name] if not check.good(s)]


def test_every_correction_reached_the_marts(steps):
    changed = [s["mart_rows_that_changed"] for n in NAMES if n.startswith("corrections") for s in steps[n] if "mart_rows_that_changed" in s]
    assert len(changed) == 6 and all(changed)


def test_without_the_change_log_the_comparison_fails(steps):
    assert any(steps["control"][0]["differences"].values())
