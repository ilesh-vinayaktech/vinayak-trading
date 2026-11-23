# ruff: noqa: E501
"""rise_tilt v1 (rule D, frozen 2026-11-22) on synthetic ranks. ENGINEERING_TEST_ONLY: nothing here is a strategy experiment and none of it may enter the validation registry."""

from datetime import date
from decimal import Decimal as D

import pytest

from algo.data.universe import Interval
from algo.market.rise_tilt import Points
from algo.strategies.nifty200_momentum import DataNotReady, IntervalMembership
from algo.strategies.registry import STRATEGIES
from algo.strategies.rise_tilt import FROZEN, RiseTilt, RiseTiltParams
from tests.unit.strategies.test_nifty200_momentum import Stub
from tests.unit.strategies.test_trend_pullback import ctx_with, members

DAY = date(2024, 1, 8)  # a Monday


def pts(pct, decision=True, day=DAY, scored=True):
    return Points(day, scored, decision, dict(pct))


def run(ids, pct, held=(), decision=True, day=DAY, scored=True):
    s = RiseTilt(RiseTiltParams(), members(ids), pts(pct, decision, day, scored))
    return s, s.on_schedule(ctx_with(Stub({}), day, held))


def test_the_frozen_rule_is_pinned():
    assert FROZEN == {
        "id": "rise_tilt", "version": "1", "buy_pct": 95.0, "keep_pct": 80.0,
        "cadence": "first session of each ISO week", "weighting": "equal", "frozen_on": "2026-11-22",
    }  # fmt: skip


def test_params_registry_and_history_need():
    assert RiseTiltParams().model_dump() == {}  # nothing to set: the rule is frozen
    with pytest.raises(ValueError):
        RiseTiltParams(buy_pct=90)  # type: ignore[call-arg]
    assert STRATEGIES["rise_tilt"] == (RiseTilt, RiseTiltParams)
    s = RiseTilt(RiseTiltParams(), members([2, 1]), pts({}))
    assert s.universe(None) == [1, 2] and (s.id, s.version) == ("rise_tilt", "1")  # type: ignore[arg-type]
    assert RiseTilt.required_history({}) == 0


def test_on_a_decision_day_the_top_ranked_are_held_with_equal_weight():
    s, t = run([1, 2, 3, 4, 5], {1: 99, 2: 96, 3: 95, 4: 94.9, 5: 10})
    assert t == {1: D("0.333333333"), 2: D("0.333333333"), 3: D("0.333333333")}
    assert (
        s.audit[-1]["entries"] == [1, 2, 3]
        and s.audit[-1]["exits"] == {}
        and s.audit[-1]["decision"] is True
    )


def test_a_held_stock_stays_while_ranked_80_or_more_and_leaves_below():
    s, t = run([1, 2, 3, 4], {1: 99, 2: 85, 3: 79.9, 4: 50}, held=[2, 3])
    assert set(t) == {1, 2} and s.audit[-1]["entries"] == [1]
    assert s.audit[-1]["exits"] == {3: "rank_below_80"}


def test_a_held_stock_with_no_rank_or_outside_the_universe_is_sold_with_its_reason():
    s, t = run(
        [1, 2], {1: 99}, held=[2, 9]
    )  # 2 is a member but not scored today; 9 is no longer a member
    assert set(t) == {1} and s.audit[-1]["exits"] == {2: "not_scored", 9: "left_universe"}


def test_ranks_of_stocks_outside_the_universe_are_ignored():
    s, t = run([1], {1: 96, 7: 99.9})
    assert set(t) == {1} and s.audit[-1]["entries"] == [1]


def test_with_nothing_to_hold_the_target_is_empty_so_the_account_goes_to_cash():
    s, t = run([1, 2], {1: 50, 2: 60}, held=[1])
    assert t == {} and s.audit[-1]["exits"] == {1: "rank_below_80"}


def test_off_decision_days_the_strategy_keeps_its_targets():
    s, t = run([1, 2], {1: 99, 2: 99}, held=[1], decision=False)
    assert t is None and s.audit[-1]["decision"] is False and s.audit[-1]["held"] == [1]


def test_missing_scores_or_members_are_an_explicit_error_never_a_quiet_skip():
    with pytest.raises(DataNotReady, match="no rise odds scores"):
        run([1], {}, scored=False)
    other_day = RiseTilt(
        RiseTiltParams(), members([1]), pts({1: 99}, day=date(2024, 1, 5))
    )  # the stored scores are of another day
    with pytest.raises(DataNotReady, match="no rise odds scores"):
        other_day.on_schedule(ctx_with(Stub({}), DAY))
    empty = RiseTilt(
        RiseTiltParams(), IntervalMembership([Interval(1, date(2025, 1, 1), None)]), pts({1: 99})
    )
    with pytest.raises(DataNotReady, match="no members"):
        empty.on_schedule(ctx_with(Stub({}), DAY))


def test_weights_never_add_to_more_than_one():
    ids = list(range(1, 8))
    _, t = run(ids, dict.fromkeys(ids, 99))
    assert sum(t.values()) <= 1 and len(set(t.values())) == 1
