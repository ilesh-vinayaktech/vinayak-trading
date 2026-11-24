from decimal import Decimal

import numpy as np

from algo.indicators.catalog import Bars
from algo.market.base_patterns import bearish
from algo.screener.engine import FIELDS, matches
from algo.screener.presets import BY_ID
from algo.screener.technical import pattern_fields


def _bars(seed: int, n: int) -> Bars:
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0.0008, 0.018, n)))
    d = lambda a: [Decimal(str(round(float(x), 4))) for x in a]  # noqa: E731
    return Bars(d(c), d(c * 1.005), d(c * 0.995), d(c), d(r.uniform(1e5, 5e5, n)))


def test_a_short_history_has_no_pattern_figures():
    out, live = pattern_fields(_bars(0, 100))
    assert live == {} and set(out) == {
        "pat_tight",
        "pat_flag",
        "pat_double_bottom",
        "pat_asc_triangle",
        "pat_sym_triangle",
        "pat_cup",
        "pat_pullback",
        "pat_count",
        "pat_bear_count",
    }
    assert all(v is None for v in out.values())


def test_the_figures_are_one_or_zero_and_the_count_adds_them_up():
    hit = 0
    for seed in range(40):
        out, live = pattern_fields(_bars(seed, 300))
        bull = [k for k in live if not bearish(k)]
        assert out["pat_count"] == len(bull)
        assert out["pat_bear_count"] == len(live) - len(bull)
        assert {out[f"pat_{k}"] for k in bull} <= {Decimal(1)}
        hit += bool(live)
    assert hit > 0


def test_the_screen_matches_a_stock_with_a_pattern_and_the_fields_exist():
    assert all(
        k in FIELDS
        for k in (
            "pat_tight",
            "pat_flag",
            "pat_double_bottom",
            "pat_asc_triangle",
            "pat_sym_triangle",
            "pat_cup",
            "pat_pullback",
            "pat_count",
        )
    )
    preset = BY_ID["base-patterns"]
    row = {"pat_count": Decimal(2), "turnover_cr": Decimal(9)}
    assert all(matches(row, c) for c in preset.conditions)
    assert not all(matches({**row, "pat_count": Decimal(0)}, c) for c in preset.conditions)
