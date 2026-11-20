"""trend_ride v2 on synthetic markets. ENGINEERING_TEST_ONLY: nothing here is a strategy experiment and none of it may enter the validation registry."""

from datetime import date
from decimal import Decimal as D

import pytest

from algo.data.universe import Interval
from algo.strategies import hold_strong
from algo.strategies.nifty200_momentum import DataNotReady, IntervalMembership
from algo.strategies.registry import STRATEGIES
from algo.strategies.trend_ride import TrendRide, TrendRideParams
from tests.unit.strategies.test_ema_macd_cross import bars_to
from tests.unit.strategies.test_hold_strong import chop, climb, crash, dip_and_recover, series
from tests.unit.strategies.test_nifty200_momentum import DAYS, LAST, Stub
from tests.unit.strategies.test_trend_pullback import ctx_with, members

P = TrendRideParams()


def quiet_climb(i):  # a weaker climb than `climb`: ranks below it
    return 100 * 1.001**i


def run(ids, closes, held=(), params=P, day=LAST):
    s = TrendRide(params, members(ids))
    return s, s.on_schedule(ctx_with(Stub(closes), day, held))


def market(strong_id=1, others=10):
    """One strong climber among `others` stocks going nowhere: only the climber is in the best fifth."""
    return {strong_id: series(climb)} | {strong_id + k: series(chop) for k in range(1, others)}


def test_params_registry_and_history_need():
    for bad in (dict(breakout=30), dict(max_positions=15), dict(cooldown=5), dict(near_high=95)):
        with pytest.raises(ValueError):
            TrendRideParams(**bad)
    assert STRATEGIES["trend_ride"] == (TrendRide, TrendRideParams)
    s = TrendRide(P, members([2, 1]))
    assert s.universe(None) == [1, 2] and (s.id, s.version) == ("trend_ride", "2")  # type: ignore[arg-type]
    assert TrendRide.required_history({}) == hold_strong.WARMUP == 252
    assert s.requirements().lookback_days >= 290 * 365 // 252


def test_only_the_strong_stock_making_a_new_high_is_bought():
    s, t = run(list(range(1, 11)), market())
    assert t == {1: D("0.1")} and s.audit[-1]["entries"] == [1]


def test_a_weak_signal_is_not_bought():
    closes = {i: series(chop) for i in range(1, 11)}
    s, t = run(list(range(1, 11)), closes)
    assert t == {} and s.audit[-1]["entries"] == []
    # a strong climber without a fresh 55-session high is not a breakout either
    closes[1] = series(lambda i: climb(i) * (0.97 if i == len(DAYS) - 1 else 1))
    s, t = run(list(range(1, 11)), closes, params=TrendRideParams(breakout=55))
    assert 1 not in t


def test_a_stock_that_just_stopped_out_is_not_bought_back_while_cooling():
    ids = list(range(1, 11))
    closes = market() | {1: series(dip_and_recover)}
    r = hold_strong.read(bars_to(closes[1], LAST)[-300:])
    assert r.firm and r.cooling and not r.sell  # strong again, but inside the cooldown
    s, t = run(ids, closes)
    assert 1 not in t and s.audit[-1]["entries"] == []


def test_entries_are_strongest_first_and_limited_by_free_slots():
    ids = list(range(1, 11))
    closes = market() | {2: series(lambda i: 100 * 1.004**i)}  # two climbers: 2 is stronger
    s, t = run(ids, closes, params=TrendRideParams(max_positions=5))
    assert s.audit[-1]["entries"] == [2, 1]
    s, t = run(ids, closes, held=[7, 8, 9, 10], params=TrendRideParams(max_positions=5))
    assert s.audit[-1]["entries"] == [2]  # one free slot: the stronger climber


def test_a_held_stock_that_is_merely_weak_is_kept():
    s, t = run(list(range(1, 11)), market() | {3: series(chop)}, held=[3])
    assert 3 in t and s.audit[-1]["exits"] == {}


def test_a_strong_sell_signal_exits():
    s, t = run(list(range(1, 11)), market() | {1: series(crash)}, held=[1])
    assert 1 not in t and s.audit[-1]["exits"] == {1: "strong_sell"}


def test_left_universe_no_bar_and_over_the_limit():
    ids = list(range(1, 22))  # 21 members: one unready is under the 5% limit
    closes = {i: series(climb) for i in ids}
    closes[2] = {d: c for d, c in closes[2].items() if d < LAST}  # no bar today
    closes[99] = series(climb)  # held, not a member
    s, t = run(ids, closes, held=[1, 2, 99])
    assert {1, 2} <= set(t) and s.audit[-1]["exits"] == {99: "left_universe"}
    assert s.audit[-1]["not_ready"] == [2]
    small = TrendRideParams(max_positions=5)
    ids = list(range(1, 22))
    closes = {i: series(climb) for i in ids} | {2: series(quiet_climb)}
    closes[3] = {d: c for d, c in closes[3].items() if d < LAST}  # held, no bar: kept first
    s, t = run(ids, closes, held=list(range(1, 8)), params=small)
    assert len(t) == 5 and 3 in t and 2 not in t  # the weakest climber goes
    assert sum(v == "over_limit" for v in s.audit[-1]["exits"].values()) == 2


def test_unready_members_and_empty_universe_stop_the_run():
    short = {d: c for d, c in series(chop).items() if d < DAYS[40]}
    with pytest.raises(DataNotReady):
        run([1, 2], {1: series(climb), 2: short})
    with pytest.raises(DataNotReady):
        run([], {})


def test_strict_mode_skips_when_membership_evidence_is_unusable():
    class Bad(IntervalMembership):
        def unusable_reason(self, day):
            return "unpublished"

    s = TrendRide(P, Bad([Interval(1, date(2000, 1, 1), None)]))
    assert s.on_schedule(ctx_with(Stub({1: series(chop)}), LAST, mode="strict")) is None
    assert s.audit[-1]["skipped"].startswith("strict")
