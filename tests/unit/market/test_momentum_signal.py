# ruff: noqa: E501
"""The momentum x delivery signal, the pure parts: the frozen numbers of the rule, the composite score, the monthly slot-filling and the 100-day exit, no look-ahead, determinism.
(The rule's evidence: scripts/study_mom_delivery.py. Stored rows and the route are in the integration tests.)"""

import numpy as np
import pandas as pd
import pytest

from algo.market import momentum_signal as ms


def panel(n_days: int = 520, n_stocks: int = 60, seed: int = 4):
    """Close, volume and delivery quantity frames (business days, stock ids as columns) liquid enough to pass the turnover floor."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2018-01-01", periods=n_days)
    ids = list(range(1, n_stocks + 1))
    close = pd.DataFrame(
        100 * np.exp(np.cumsum(rng.normal(0.0006, 0.02, (n_days, n_stocks)), axis=0)),
        index=days,
        columns=ids,
    )
    volume = pd.DataFrame(rng.uniform(2e6, 3e6, (n_days, n_stocks)), index=days, columns=ids)
    delivery = volume * pd.DataFrame(
        rng.uniform(0.2, 0.8, (n_days, n_stocks)), index=days, columns=ids
    )
    return close, volume, delivery


def test_the_rule_is_the_frozen_one():
    assert (ms.SLOTS, ms.DELIVERY_FLOOR, ms.DMA, ms.MOM_LOOKBACK, ms.MOM_SKIP) == (
        20,
        0.2,
        100,
        252,
        21,
    )
    assert (ms.MIN_TURNOVER_CR, ms.DELIVERY_WINDOW, ms.TOP_CANDIDATES) == (5.0, 60, 40)


def test_score_is_the_rank_sum_and_drops_the_worst_delivery():
    close, volume, delivery = panel()
    score, rank_pct, _ = ms.prepare(close, volume, delivery)
    day = close.index[-1]
    s = score.loc[day].dropna()
    assert 0.7 * 60 <= len(s) <= 0.85 * 60  # the worst 20% of delivery rank is not scored
    assert (s > 0).all() and (s <= 2.0).all()  # two percentile ranks, each in (0, 1]
    r = rank_pct.loc[day].dropna()
    assert r.max() == pytest.approx(100.0) and r.min() > 0
    assert r.idxmax() == s.idxmax()


def test_a_stock_with_no_delivery_figure_is_not_scored():
    close, volume, delivery = panel()
    delivery[7] = np.nan
    score, _, _ = ms.prepare(close, volume, delivery)
    assert score[7].isna().all()


def test_an_illiquid_stock_is_not_scored():
    close, volume, delivery = panel()
    volume[3] = 1000.0  # turnover far under Rs 5 crore
    score, _, _ = ms.prepare(close, volume, delivery)
    assert score[3].isna().all()


def test_signals_follow_the_rule():
    close, volume, delivery = panel()
    rows = ms.run(close, volume, delivery, start=close.index[300].date())
    assert not rows.empty and set(rows.action) <= {"BUY", "HOLD", "SELL"}
    _, _, below = ms.prepare(close, volume, delivery)
    held_per_day = rows[rows.in_position].groupby("day").size()
    assert held_per_day.max() <= ms.SLOTS  # never more than the slots
    month_end = {
        d.date()
        for d, nxt in zip(close.index[:-1], close.index[1:], strict=True)
        if nxt.month != d.month
    }
    for r in rows[rows.action == "BUY"].itertuples():
        assert (
            r.day in month_end and r.in_position and r.entry_day == r.day and r.rank_pct is not None
        )
        assert not below.loc[
            pd.Timestamp(r.day), r.instrument_id
        ]  # never bought under its 100-day average
    for r in rows[rows.action == "SELL"].itertuples():
        assert (
            below.loc[pd.Timestamp(r.day), r.instrument_id] and not r.in_position
        )  # the only exit
        bought = rows[
            (rows.instrument_id == r.instrument_id) & (rows.action == "BUY") & (rows.day < r.day)
        ]
        assert not bought.empty  # a sell always follows a buy
    for r in rows[rows.action == "HOLD"].itertuples():
        assert r.in_position and r.entry_day is not None and r.entry_day < r.day


def test_a_sold_stock_can_be_bought_again_later_and_slots_are_reused():
    close, volume, delivery = panel(n_days=900)
    rows = ms.run(close, volume, delivery, start=close.index[300].date())
    buys = rows[rows.action == "BUY"].groupby("instrument_id").size()
    assert (buys > 1).any()  # some stock was stopped out and returned
    assert (rows.action == "SELL").sum() > 0


def test_no_look_ahead_truncating_the_data_changes_nothing_before_it():
    close, volume, delivery = panel(n_days=700)
    start = close.index[300].date()
    full = ms.run(close, volume, delivery, start=start)
    month_ends = [
        d for d, nxt in zip(close.index[:-1], close.index[1:], strict=True) if nxt.month != d.month
    ]
    for cut in (month_ends[-3], close.index[-40]):
        part = ms.run(close.loc[:cut], volume.loc[:cut], delivery.loc[:cut], start=start)
        want = full[full.day <= cut.date()].reset_index(drop=True)
        pd.testing.assert_frame_equal(part.reset_index(drop=True), want)


def test_same_inputs_give_the_same_rows():
    close, volume, delivery = panel()
    a = ms.run(close, volume, delivery, start=close.index[300].date())
    b = ms.run(close, volume, delivery, start=close.index[300].date())
    pd.testing.assert_frame_equal(a, b)


def test_a_stock_with_no_bars_for_a_month_leaves_its_slot():
    close, volume, delivery = panel(n_days=520)
    rows = ms.run(close, volume, delivery, start=close.index[300].date())
    held = rows[(rows.action == "HOLD")].instrument_id.iloc[0]
    gone = close.index[400]
    close2 = close.copy()
    close2.loc[gone:, held] = np.nan  # the stock stops trading
    after = ms.run(close2, volume, delivery, start=close.index[300].date())
    late = after[(after.day > close.index[450].date()) & (after.instrument_id == held)]
    assert late.empty  # not held forever: the slot is released silently


def test_too_little_history_gives_no_rows():
    close, volume, delivery = panel(n_days=200)
    assert ms.run(close, volume, delivery, start=close.index[0].date()).empty
