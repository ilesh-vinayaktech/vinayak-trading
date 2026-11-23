# ruff: noqa: E501
"""The stock risk card: ATR, worst dip, liquidity and a risk-based position size, on bars with known answers."""

from decimal import Decimal

import pytest

from algo.market import risk_card


def flat(n=60, price=100.0, rng=2.0, turnover=5e7):
    """Every bar spans price +-rng/2, closes unchanged: ATR is exactly rng."""
    return [price + rng / 2] * n, [price - rng / 2] * n, [price] * n, [turnover] * n


def test_atr_of_constant_range_bars_is_that_range_and_atr_pct_is_against_the_close():
    out = risk_card.profile(*flat())
    assert out["atr"] == pytest.approx(2.0) and out["atr_pct"] == pytest.approx(2.0)
    assert out["stop_distance"] == pytest.approx(4.0)  # 2 ATR


def test_a_gap_counts_in_true_range():
    high, low, close, t = flat(30)
    high[-1], low[-1], close[-1] = 111.0, 109.0, 110.0  # gaps up 10 over the previous close of 100
    assert risk_card.profile(high, low, close, t)["atr"] > 2.5


def test_max_drawdown_is_the_worst_peak_to_trough_in_the_last_year():
    close = [100.0] * 20 + [200.0] * 5 + [100.0] * 5 + [150.0] * 30
    out = risk_card.profile(close, close, close, [1e7] * len(close))
    assert out["max_drawdown_pct"] == pytest.approx(-50.0)
    assert out["worst_day_pct"] == pytest.approx(-50.0)


def test_liquidity_is_the_median_traded_value_so_one_huge_day_does_not_move_it():
    high, low, close, t = flat(60)
    t[-3] = 1e12
    assert risk_card.profile(high, low, close, t)["adv_value"] == pytest.approx(5e7)


def test_too_few_bars_gives_none():
    assert risk_card.profile(*flat(10)) is None


def test_size_risks_the_given_rupees_over_the_stop_distance():
    s = risk_card.size(Decimal(1000), Decimal(100), Decimal(4), adv_value=Decimal(10**9))
    assert s["qty"] == 250 and s["value"] == Decimal(25000) and s["limited_by"] == "risk"


def test_size_is_capped_by_a_share_of_daily_turnover_and_says_so():
    s = risk_card.size(Decimal(100000), Decimal(100), Decimal(1), adv_value=Decimal(200000))
    assert s["qty"] == 100 and s["limited_by"] == "liquidity"  # 5% of 2 lakh = 10,000 -> 100 shares


def test_size_with_no_stop_distance_or_price_is_zero_not_a_crash():
    assert risk_card.size(Decimal(1000), Decimal(100), Decimal(0), adv_value=Decimal(1))["qty"] == 0
    assert risk_card.size(Decimal(1000), Decimal(0), Decimal(4), adv_value=Decimal(1))["qty"] == 0


def test_cost_share_of_move_is_round_trip_pct_over_atr_pct_and_the_words_follow_it():
    assert risk_card.cost_vs_move(0.4, 2.0) == pytest.approx(0.2)
    assert "cheap" in risk_card.cost_words(0.05)
    assert "heavy" in risk_card.cost_words(0.5)
