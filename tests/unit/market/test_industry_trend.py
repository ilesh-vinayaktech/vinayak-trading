# ruff: noqa: E501
"""Industry rotation over five years: relative strength against the market, phase, history by quarter and year, and the plain-words summary, on made-up prices with known answers."""

import numpy as np
import pandas as pd
import pytest

from algo.market import industry_trend as it

N = 1700  # about 6.7 years of sessions
DAYS = pd.bdate_range("2019-06-03", periods=N)
DRIFT = {"Up": 0.0015, "Mid": 0.0004, "Flat": 0.0, "Down": -0.0010, "Worse": -0.0020, "Meh": 0.0001}


def panel(per_industry=6, drift=DRIFT, seed=3):
    rng = np.random.default_rng(seed)
    cols, sector, series = [], {}, {}
    iid = 0
    for name, d in drift.items():
        for _ in range(per_industry):
            iid += 1
            series[iid] = 100 * np.exp(np.cumsum(d + rng.normal(0, 0.004, N)))
            sector[iid] = name
            cols.append(iid)
    close = pd.DataFrame(series, index=DAYS)
    traded = pd.DataFrame(1e9, index=DAYS, columns=cols)
    return close, traded, sector


def test_industries_come_out_in_order_of_their_strength_against_the_market():
    out = it.analyse(*panel())
    assert [g["name"] for g in out["industries"]] == ["Up", "Mid", "Meh", "Flat", "Down", "Worse"]
    g = {x["name"]: x for x in out["industries"]}
    assert g["Up"]["rs"]["m6"] > 0 > g["Worse"]["rs"]["m6"]
    assert g["Up"]["rank"] == 1 and g["Worse"]["rank"] == 6


def test_relative_strength_is_the_industry_median_return_minus_the_market_median_over_the_window():
    close, traded, sector = panel()
    out = it.analyse(close, traded, sector)
    r = close.iloc[-1] / close.iloc[-1 - 63] - 1
    mkt = float(r.median())
    ind = float(r[[c for c, s in sector.items() if s == "Up"]].median())
    assert {x["name"]: x for x in out["industries"]}["Up"]["rs"]["m3"] == pytest.approx(
        100 * (ind - mkt)
    )


def test_phase_follows_the_level_and_the_direction_of_strength():
    assert it.phase(2.0, 1.0) == "Leading"
    assert it.phase(2.0, -1.0) == "Weakening"
    assert it.phase(-2.0, 1.0) == "Improving"
    assert it.phase(-2.0, -1.0) == "Lagging"


def test_history_has_one_excess_per_quarter_and_per_year_and_the_current_period_is_marked_partial():
    out = it.analyse(*panel())
    g = out["industries"][0]
    assert (
        len(g["quarters"]) == it.QUARTERS + 1  # 20 finished quarters and the one still running
        and g["quarters"][-1]["partial"] is True
        and g["quarters"][-2]["partial"] is False
    )
    assert [y["year"] for y in g["years"]][-1] == out["as_of"][:4] and g["years"][-1][
        "partial"
    ] is True
    assert len([y for y in g["years"] if not y["partial"]]) == it.YEARS
    assert g["ahead_years"] == it.YEARS  # the strongest industry beat the market in every full year


def test_completed_periods_do_not_change_when_later_prices_arrive():
    close, traded, sector = panel()
    cut = len(close) - 200
    early = it.analyse(close.iloc[:cut], traded.iloc[:cut], sector)
    late = it.analyse(close, traded, sector)
    a = {x["name"]: x["quarters"] for x in early["industries"]}["Up"]
    b = {x["name"]: x["quarters"] for x in late["industries"]}["Up"]
    done = {q["quarter"]: q["excess"] for q in a if not q["partial"]}
    assert done and all(
        q["excess"] == pytest.approx(done[q["quarter"]]) for q in b if q["quarter"] in done
    )


def test_same_inputs_give_identical_output():
    assert it.analyse(*panel()) == it.analyse(*panel())


def test_an_industry_with_too_few_liquid_stocks_is_left_out_and_named():
    close, traded, sector = panel()
    traded.loc[:, [c for c, s in sector.items() if s == "Mid"][:3]] = (
        1.0  # three of its six stocks are illiquid
    )
    out = it.analyse(close, traded, sector)
    assert "Mid" not in [g["name"] for g in out["industries"]]
    assert out["skipped"] == [{"name": "Mid", "stocks": 3}]


def test_too_little_history_gives_none():
    close, traded, sector = panel()
    assert it.analyse(close.iloc[:200], traded.iloc[:200], sector) is None


def test_the_summary_names_who_leads_who_lags_and_who_is_consistent():
    out = it.analyse(*panel())
    s = it.summarise(out)
    assert "Up" in s.split("Lagging")[0] and "Worse" in s.split("Lagging")[1]
    assert "ahead of the market in all 5 years" in s and "Up" in s
    assert "does not predict" in s  # the honest caveat travels with the summary


def test_an_industry_that_led_but_has_fallen_behind_in_the_last_quarter_is_weakening_not_leading():
    close, traded, sector = panel()
    rng = np.random.default_rng(9)
    for c in [
        c for c, s in sector.items() if s == "Meh"
    ]:  # strong until 50 sessions before the end, falling after
        d = np.where(np.arange(N) < N - 50, 0.004, -0.003) + rng.normal(0, 0.004, N)
        close[c] = 100 * np.exp(np.cumsum(d))
    g = {x["name"]: x for x in it.analyse(close, traded, sector)["industries"]}["Meh"]
    assert g["rs"]["m6"] > 0 > g["rs"]["m3"] and g["phase"] == "Weakening"
