"""Industry fundamentals and flows: medians over the stocks that have the figure, and nothing when too few do."""

import pytest

from algo.market import industry_stats as ist


def rows(key, vals):
    return [{key: v} for v in vals]


def test_the_median_is_taken_over_the_stocks_that_have_the_figure_and_strings_count():
    out = ist.summarize(rows("pe", [10, "20", 30, 40, 50, None, "x"]))
    assert out["pe"] == {"median": 30.0, "n": 5}


def test_fewer_than_five_values_gives_no_median_so_one_odd_stock_cannot_speak_for_an_industry():
    assert ist.summarize(rows("roe", [10, 12, 14, 16]))["roe"] == {"median": None, "n": 4}


def test_an_even_count_takes_the_middle_pair_average():
    assert ist.summarize(rows("roe", [1, 2, 3, 4, 5, 6]))["roe"]["median"] == pytest.approx(3.5)


def test_every_reported_measure_is_present_even_with_no_data():
    out = ist.summarize([])
    assert set(out) == set(ist.MEASURES) | {"insider_buying"}
    assert all(out[k] == {"median": None, "n": 0} for k in ist.MEASURES)
    assert out["insider_buying"] == {"stocks": 0, "buys": 0}


def test_insider_buying_counts_the_stocks_with_a_buy_in_90_days_and_all_the_buys():
    out = ist.summarize(rows("insider_buys_90d", [0, 2, 1, None, 0]))
    assert out["insider_buying"] == {"stocks": 2, "buys": 3}


def test_booleans_and_nan_are_not_numbers():
    out = ist.summarize(rows("pe", [True, float("nan"), 1, 2, 3, 4, 5]))
    assert out["pe"]["n"] == 5
