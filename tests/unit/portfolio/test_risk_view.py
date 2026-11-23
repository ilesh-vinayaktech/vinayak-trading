# ruff: noqa: E501
"""Portfolio risk view: concentration, sectors, correlation, volatility and beta on holdings with known answers."""

from datetime import date, timedelta

import numpy as np
import pytest

from algo.portfolio import risk_view

D0 = date(2026, 1, 1)


def days(n):
    return [D0 + timedelta(days=i) for i in range(n)]


def series(vals):
    return dict(zip(days(len(vals)), vals, strict=True))


def rng_returns(seed, n=100):
    return list(np.random.default_rng(seed).normal(0, 0.01, n))


def test_weights_are_shares_of_total_equity_so_cash_counts_and_sectors_sum_by_group():
    out = risk_view.analyse(
        {"A": 300.0, "B": 100.0, "C": 100.0},
        cash=500.0,
        returns={},
        market={},
        sector_of={"A": "Banks", "B": "Banks", "C": None},
    )
    assert out["cash_pct"] == pytest.approx(50.0)
    assert out["top"] == {"symbol": "A", "pct": pytest.approx(30.0)}
    assert out["sectors"] == [
        {"sector": "Banks", "pct": pytest.approx(40.0)},
        {"sector": "Unclassified", "pct": pytest.approx(10.0)},
    ]


def test_effective_names_is_one_over_herfindahl_of_the_stock_weights():
    assert risk_view.analyse({"A": 1.0, "B": 1.0, "C": 1.0, "D": 1.0}, 0.0, {}, {}, {})[
        "effective_names"
    ] == pytest.approx(4.0)
    assert (
        risk_view.analyse({"A": 97.0, "B": 1.0, "C": 1.0, "D": 1.0}, 0.0, {}, {}, {})[
            "effective_names"
        ]
        < 1.1
    )


def test_two_identical_stocks_are_perfectly_correlated_and_beta_is_one_against_themselves():
    r = rng_returns(1)
    out = risk_view.analyse(
        {"A": 50.0, "B": 50.0}, 0.0, {"A": series(r), "B": series(r)}, series(r), {}
    )
    assert out["avg_correlation"] == pytest.approx(1.0)
    assert out["beta"] == pytest.approx(1.0)
    assert out["volatility_pct"] == pytest.approx(100 * np.std(r, ddof=1) * np.sqrt(250), rel=0.02)


def test_cash_lowers_beta_and_volatility_in_proportion():
    r = rng_returns(2)
    full = risk_view.analyse({"A": 100.0}, 0.0, {"A": series(r)}, series(r), {})
    half = risk_view.analyse({"A": 100.0}, 100.0, {"A": series(r)}, series(r), {})
    assert half["beta"] == pytest.approx(full["beta"] / 2) and half[
        "volatility_pct"
    ] == pytest.approx(full["volatility_pct"] / 2)


def test_two_unrelated_stocks_diversify_so_volatility_is_below_either_alone():
    a, b = rng_returns(3), rng_returns(4)
    both = risk_view.analyse(
        {"A": 50.0, "B": 50.0}, 0.0, {"A": series(a), "B": series(b)}, series(a), {}
    )
    alone = risk_view.analyse({"A": 100.0}, 0.0, {"A": series(a)}, series(a), {})
    assert both["volatility_pct"] < alone["volatility_pct"] and abs(both["avg_correlation"]) < 0.3


def test_too_few_common_days_leaves_the_return_statistics_empty_but_keeps_the_weights():
    r = rng_returns(5, 20)
    out = risk_view.analyse({"A": 100.0}, 0.0, {"A": series(r)}, series(r), {})
    assert (
        out["volatility_pct"] is None
        and out["beta"] is None
        and out["avg_correlation"] is None
        and out["top"]["pct"] == pytest.approx(100.0)
    )


def test_a_holding_with_no_returns_is_listed_as_missing_and_the_rest_still_work():
    r = rng_returns(6)
    out = risk_view.analyse({"A": 50.0, "B": 50.0}, 0.0, {"A": series(r)}, series(r), {})
    assert out["missing_history"] == ["B"] and out["beta"] is not None


def test_an_empty_book_is_all_cash_and_nothing_else():
    out = risk_view.analyse({}, 1000.0, {}, {}, {})
    assert (
        out["cash_pct"] == 100.0
        and out["top"] is None
        and out["effective_names"] is None
        and out["sectors"] == []
    )


def test_max_drawdown_is_the_worst_peak_to_trough_of_the_equity_curve():
    assert risk_view.max_drawdown([100, 120, 90, 110]) == pytest.approx(-25.0)
    assert risk_view.max_drawdown([100, 110]) == 0.0
    assert risk_view.max_drawdown([]) is None
