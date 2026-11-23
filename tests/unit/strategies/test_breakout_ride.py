"""breakout_ride v1 (frozen) on synthetic markets. ENGINEERING_TEST_ONLY: nothing here is a strategy experiment and none of it may enter the validation registry."""

from datetime import date
from decimal import Decimal as D

import pytest

from algo.data.universe import Interval
from algo.strategies import hold_strong
from algo.strategies.breakout_ride import FROZEN, BreakoutRide, BreakoutRideParams
from algo.strategies.nifty200_momentum import DataNotReady, IntervalMembership
from algo.strategies.registry import STRATEGIES
from tests.unit.strategies.test_ema_macd_cross import bars_to
from tests.unit.strategies.test_hold_strong import chop, climb, crash, dip_and_recover, series
from tests.unit.strategies.test_nifty200_momentum import DAYS, LAST, Stub
from tests.unit.strategies.test_trend_pullback import ctx_with, members

P = BreakoutRideParams()


def run(ids, closes, held=(), params=P, day=LAST):
    s = BreakoutRide(params, members(ids))
    return s, s.on_schedule(ctx_with(Stub(closes), day, held))


def breakout_of_a_flat_stock(
    i,
):  # sideways for the whole history, then a 5% jump above every earlier close on the last day
    return 105 if i == len(DAYS) - 1 else chop(i)


def test_the_frozen_rules_are_pinned():
    assert FROZEN == {
        "id": "breakout_ride", "version": "1", "breakout": 20, "cooldown": 20, "warmup": 252,
        "exit": {"confirm": 3, "ema": 50, "stop_window": 22, "atr_len": 14, "atr_mult": 4},
        "order": "126-session return, highest first", "slots": [10, 20], "frozen_on": "2026-11-21",
    }  # fmt: skip
    assert (
        hold_strong.CONFIRM,
        hold_strong.EMA_LEN,
        hold_strong.STOP_WINDOW,
        hold_strong.ATR_LEN,
        hold_strong.ATR_MULT,
    ) == (3, 50, 22, 14, 4)


def test_params_registry_and_history_need():
    assert P.max_positions == 10
    assert BreakoutRideParams(max_positions=20).max_positions == 20
    for bad in (dict(max_positions=5), dict(max_positions=15), dict(breakout=30), dict(cooldown=5)):
        with pytest.raises(ValueError):
            BreakoutRideParams(**bad)
    assert STRATEGIES["breakout_ride"] == (BreakoutRide, BreakoutRideParams)
    s = BreakoutRide(P, members([2, 1]))
    assert s.universe(None) == [1, 2] and (s.id, s.version) == ("breakout_ride", "1")  # type: ignore[arg-type]
    assert BreakoutRide.required_history({}) == hold_strong.WARMUP == 252


def test_a_fresh_high_is_bought_even_in_a_stock_that_is_not_strong():
    ids = list(range(1, 11))
    closes = {i: series(chop) for i in ids} | {1: series(breakout_of_a_flat_stock)}
    r = hold_strong.read(bars_to(closes[1], LAST)[-300:])
    assert not r.firm  # trend ride v2 would refuse it: no uptrend, not near a rising high
    s, t = run(ids, closes)
    assert t == {1: D("0.1")} and s.audit[-1]["entries"] == [1]


def test_a_stock_with_no_fresh_high_is_not_bought():
    ids = list(range(1, 11))
    s, t = run(ids, {i: series(chop) for i in ids})
    assert t == {} and s.audit[-1]["entries"] == []


def test_a_stock_that_just_stopped_out_is_not_bought_back_while_cooling():
    ids = list(range(1, 11))
    closes = {i: series(chop) for i in ids} | {1: series(dip_and_recover)}
    r = hold_strong.read(bars_to(closes[1], LAST)[-300:])
    assert r.cooling and not r.sell
    s, t = run(ids, closes)
    assert 1 not in t and s.audit[-1]["entries"] == []


def test_entries_are_strongest_first_and_limited_by_free_slots_at_10_and_20():
    ids = list(range(1, 25))
    closes = {i: series(chop) for i in ids} | {
        1: series(climb),
        2: series(lambda i: 100 * 1.004**i),
    }  # two fresh highs: 2 has the higher 126-session return
    s, t = run(ids, closes)
    assert s.audit[-1]["entries"] == [2, 1]
    held = list(range(3, 12))  # nine held, one free slot of ten
    s, t = run(ids, closes, held=held)
    assert s.audit[-1]["entries"] == [2]
    s, t = run(ids, closes, held=held, params=BreakoutRideParams(max_positions=20))
    assert s.audit[-1]["entries"] == [2, 1] and all(
        v == D("0.05") for v in t.values()
    )  # twenty slots, a twentieth each


def test_a_held_stock_that_is_merely_weak_is_kept_and_a_strong_sell_exits():
    ids = list(range(1, 11))
    s, t = run(ids, {i: series(chop) for i in ids}, held=[3])
    assert 3 in t and s.audit[-1]["exits"] == {}
    s, t = run(ids, {i: series(chop) for i in ids} | {1: series(crash)}, held=[1])
    assert 1 not in t and s.audit[-1]["exits"] == {1: "strong_sell"}


def test_left_universe_no_bar_and_over_the_limit():
    ids = list(range(1, 22))
    closes = {i: series(climb) for i in ids}
    closes[2] = {d: c for d, c in closes[2].items() if d < LAST}  # no bar today
    closes[99] = series(climb)  # held, not a member
    s, t = run(ids, closes, held=[1, 2, 99])
    assert (
        {1, 2} <= set(t)
        and s.audit[-1]["exits"] == {99: "left_universe"}
        and s.audit[-1]["not_ready"] == [2]
    )
    closes = {i: series(climb) for i in ids}
    closes[3] = {d: c for d, c in closes[3].items() if d < LAST}  # held, no bar: kept first
    s, t = run(ids, closes, held=list(range(1, 13)))  # twelve held, ten allowed
    assert len(t) == 10 and 3 in t
    assert sum(v == "over_limit" for v in s.audit[-1]["exits"].values()) == 2


def test_unready_members_and_empty_universe_stop_the_run_and_strict_mode_skips_bad_evidence():
    short = {d: c for d, c in series(chop).items() if d < DAYS[40]}
    with pytest.raises(DataNotReady):
        run([1, 2], {1: series(climb), 2: short})
    with pytest.raises(DataNotReady):
        run([], {})

    class Bad(IntervalMembership):
        def unusable_reason(self, day):
            return "unpublished"

    s = BreakoutRide(P, Bad([Interval(1, date(2000, 1, 1), None)]))
    assert s.on_schedule(ctx_with(Stub({1: series(chop)}), LAST, mode="strict")) is None
    assert s.audit[-1]["skipped"].startswith("strict")
