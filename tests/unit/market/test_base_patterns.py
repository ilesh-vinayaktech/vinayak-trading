import numpy as np
import pytest

from algo.market import base_patterns as bp


def _walk(seed: int, n: int = 2500):
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0.0008, 0.018, n)))
    h = c * (1 + abs(r.normal(0, 0.008, n)))
    lo = c * (1 - abs(r.normal(0, 0.008, n)))
    return list(h), list(lo), list(c), list(r.uniform(1e5, 5e5, n))


def test_all_four_patterns_are_found_and_each_has_a_stop_under_its_trigger():
    seen = set()
    for seed in range(12):
        for f in bp.find(*_walk(seed)):
            seen.add(f.kind)
            assert (
                f.trigger < f.stop if bp.bearish(f.kind) else 0 < f.stop < f.trigger
            ) and f.start <= f.signal
            assert f.lines if f.kind != "flat" else True
            for ln in f.lines:
                assert len(ln) >= 2 and all(0 <= i <= f.signal and px > 0 for i, px in ln)
            assert (f.trigger - f.stop) / f.trigger <= bp.MAXRISK / (1 - bp.MAXRISK) + 1e-9
            assert f.state in {"waiting", "breakout", "stopped", "failed", "expired", "done"}
            assert (f.fill is None) == (f.state in {"waiting", "failed", "expired"})
    assert seen == set(bp.KINDS) and "flat" not in seen


def test_a_signal_never_depends_on_bars_after_it():
    h, lo, c, v = _walk(1, 900)
    full = bp.detect(*(np.array(x) for x in (c, h, lo, v)), controls=True)
    for cut in (400, 650):
        part = bp.detect(*(np.array(x[: cut + 1]) for x in (c, h, lo, v)), controls=True)
        for k in full:
            assert [s for s in full[k] if s[0] <= cut] == part[k], k


def test_first_limits_the_scan_to_the_newest_bars():
    h, lo, c, v = _walk(0, 900)
    recent = bp.find(h, lo, c, v, first=len(c) - 12)
    assert all(f.signal >= len(c) - 12 for f in recent)


def test_too_little_or_broken_history_gives_nothing():
    h, lo, c, v = _walk(0, 100)
    assert bp.find(h, lo, c, v) == []
    h, lo, c, v = _walk(0, 400)
    c[5] = float("nan")
    assert bp.find(h, lo, c, v) == []


def test_the_state_of_an_order_follows_the_bars_after_the_signal():
    n = 40
    sig = (10, 102.0, 95.0, 5)

    def bars(hi, lo_):
        h, lo = np.full(n, 101.0), np.full(n, 99.0)
        for d, x in hi.items():
            h[d] = x
        for d, x in lo_.items():
            lo[d] = x
        return h, lo

    assert bp._state(sig, *bars({}, {}))[0] == "expired"
    assert bp._state((35, 102.0, 95.0, 5), *bars({}, {}))[0] == "waiting"
    assert bp._state(sig, *bars({}, {12: 94.0}))[0] == "failed"
    assert bp._state(sig, *bars({12: 103.0}, {}))[0] == "done"
    assert bp._state((30, 102.0, 95.0, 5), *bars({36: 103.0}, {}))[0] == "breakout"
    assert bp._state(sig, *bars({12: 103.0}, {15: 94.0})) == ("stopped", 12)


def test_active_keeps_the_newest_live_finding_of_each_kind_and_describe_names_the_prices():
    old = bp.Found("flag", 1, 5, 10.0, 9.0, "waiting", None, ())
    new = bp.Found("flag", 8, 12, 11.0, 10.0, "waiting", None, ())
    done = bp.Found("cup", 1, 5, 10.0, 9.0, "done", 6, ())
    got = bp.active([old, new, done])
    assert got == {"flag": new}
    tone, text, detail = bp.describe(new)
    assert (
        tone == "info"
        and "Bull flag" in text
        and "11.00" in text
        and "10.00" in detail
        and "no edge" in detail
    )
    tone, text, _ = bp.describe(bp.Found("cup", 1, 5, 10.0, 9.0, "breakout", 6, ()))
    assert tone == "good" and "broke out" in text


@pytest.mark.parametrize("high", [True, False])
def test_pivots_are_the_extremes_of_their_window(high):
    peak = np.array([1, 2, 3, 4, 5, 6, 9, 5, 4, 3, 2, 1, 0, -1.0])  # K=5 bars each side of index 6
    assert list(bp.pivots(peak if high else -peak, high)) == [6]


def test_a_bearish_finding_reads_as_a_break_down_with_the_stop_above():
    f = bp.Found("double_top", 1, 5, 90.0, 95.0, "waiting", None, ())
    tone, text, detail = bp.describe(f)
    assert (
        tone == "bad"
        and "breaks below 90.00" in text
        and "95.00" in detail
        and "long-only" in detail
    )
    assert (
        "broke down" in bp.describe(bp.Found("bear_flag", 1, 5, 90.0, 95.0, "breakout", 6, ()))[1]
    )
    assert bp.bearish("double_top") and not bp.bearish("flag")
