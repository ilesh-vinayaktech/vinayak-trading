"""SATS (Self-Aware Trend System) against the float port in scripts/study_sats.py, written separately from the same Pine source."""

import random
import sys
from decimal import Decimal as D
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from algo.indicators.catalog import CATALOG, Bars, compute
from algo.indicators.sats import sats

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from study_sats import PRESETS, signals


def walk(seed, n=420, vol=0.03):
    rng = random.Random(seed)
    price, h, lo, c = 100.0, [], [], []
    for i in range(n):
        drift = 0.006 if (i // 60) % 2 == 0 else -0.006  # trends that reverse
        new = price * (1 + drift + rng.uniform(-vol, vol))
        h.append(round(max(price, new) * (1 + rng.uniform(0, 0.01)), 2))
        lo.append(round(min(price, new) * (1 - rng.uniform(0, 0.01)), 2))
        c.append(round(new, 2))
        price = new
    return h, lo, c


def dec(xs):
    return [D(str(x)) for x in xs]


def run(h, lo, c, atr=21, width="2.5", er=30):
    return sats(dec(h), dec(lo), dec(c), atr, D(width), er)


@pytest.mark.parametrize("preset", ["SWING", "CUSTOM", "SCALPING"])
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_trend_and_bands_agree_with_the_float_port(preset, seed):
    h, lo, c = walk(seed)
    atr_len, width, er_len, _ = PRESETS[preset]
    hs, ls, cs = (pd.Series(x) for x in (h, lo, c))
    trend, _, _, bands = signals(hs, ls, cs, pd.Series(np.ones(len(c))), preset, True)
    out = run(h, lo, c, atr_len, str(width), er_len)
    for t in range(atr_len, len(c)):
        key, other, band = ("up", "down", 0) if trend[t] == 1 else ("down", "up", 1)
        assert out[other][t] is None, t
        assert float(out[key][t]) == pytest.approx(bands[band, t], rel=1e-9), t
    warm = max(50, atr_len + 98)
    flips = [t for t in range(warm, len(c)) if trend[t] != trend[t - 1]]
    assert flips  # the data does flip, so the signal check below is not empty
    assert [t for t, v in enumerate(out["buy"]) if v is not None] == [
        t for t in flips if trend[t] == 1
    ]
    assert [t for t, v in enumerate(out["sell"]) if v is not None] == [
        t for t in flips if trend[t] == -1
    ]


def test_nothing_before_the_atr_and_no_signal_before_the_warm_up():
    out = run(*walk(5, n=100), atr=10, er=14)
    assert all(v is None for s in out.values() for v in s[:9])
    assert out["up"][9] is not None or out["down"][9] is not None
    assert all(v is None for v in out["buy"] + out["sell"])  # 100 bars < the 108-bar warm-up


def test_flat_prices_and_empty_input_do_not_divide_by_zero():
    flat = run([10] * 150, [10] * 150, [10] * 150)
    assert flat["up"][-1] == D(10) and all(v is None for v in flat["sell"])
    assert run([], [], []) == {"up": [], "down": [], "buy": [], "sell": []}


@settings(max_examples=15, deadline=None)
@given(st.integers(0, 10_000), st.integers(120, 300))
def test_no_lookahead_deterministic_and_one_side_at_a_time(seed, cut):
    h, lo, c = walk(seed, n=320)
    full = run(h, lo, c)
    part = run(h[:cut], lo[:cut], c[:cut])
    assert part == {k: v[:cut] for k, v in full.items()}
    assert run(h, lo, c) == full
    for t in range(20, 320):
        assert (full["up"][t] is None) != (full["down"][t] is None)
        if full["buy"][t] is not None:
            assert full["buy"][t] == full["up"][t] and full["down"][t - 1] is not None
        if full["sell"][t] is not None:
            assert full["sell"][t] == full["down"][t] and full["up"][t - 1] is not None


def test_it_is_in_the_catalogue():
    ind = CATALOG["sats"]
    assert (ind.pane, ind.group) == ("overlay", "Trend")
    assert [(o.key, o.kind) for o in ind.outputs] == [
        ("up", "line"),
        ("down", "line"),
        ("buy", "dots"),
        ("sell", "dots"),
    ]
    h, lo, c = walk(2)
    b = Bars(dec(c), dec(h), dec(lo), dec(c), [D(1)] * len(c))
    _, params, out = compute("sats", b)
    assert params == {"length": D(21), "mult": D("2.5"), "er": D(30)}
    assert out == run(h, lo, c)
