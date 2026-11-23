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


def run(close, traded, sector):
    """The groups are the sectors of the made-up stocks; the market is all of them."""
    groups: dict[str, list[int]] = {}
    for i, g in sector.items():
        groups.setdefault(g, []).append(i)
    return it.analyse(close, traded, groups, list(sector))


def test_industries_come_out_in_order_of_their_strength_against_the_market():
    out = run(*panel())
    assert [g["name"] for g in out["industries"]] == ["Up", "Mid", "Meh", "Flat", "Down", "Worse"]
    g = {x["name"]: x for x in out["industries"]}
    assert g["Up"]["rs"]["m6"] > 0 > g["Worse"]["rs"]["m6"]
    assert g["Up"]["rank"] == 1 and g["Worse"]["rank"] == 6


def test_relative_strength_is_the_industry_median_return_minus_the_market_median_over_the_window():
    close, traded, sector = panel()
    out = run(close, traded, sector)
    r = close.iloc[-1] / close.iloc[-1 - 63] - 1
    mkt = float(r.median())
    ind = float(r[[c for c, s in sector.items() if s == "Up"]].median())
    assert {x["name"]: x for x in out["industries"]}["Up"]["rs"]["m3"] == pytest.approx(
        100 * (ind - mkt)
    )


def test_phase_follows_the_level_and_the_direction_of_strength():
    assert it.phase(2.0, 1.0) == "Strong"
    assert it.phase(2.0, -1.0) == "Fading"
    assert it.phase(-2.0, 1.0) == "Recovering"
    assert it.phase(-2.0, -1.0) == "Weak"


def test_history_has_one_excess_per_quarter_and_per_year_and_the_current_period_is_marked_partial():
    out = run(*panel())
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
    early = run(close.iloc[:cut], traded.iloc[:cut], sector)
    late = run(close, traded, sector)
    a = {x["name"]: x["quarters"] for x in early["industries"]}["Up"]
    b = {x["name"]: x["quarters"] for x in late["industries"]}["Up"]
    done = {q["quarter"]: q["excess"] for q in a if not q["partial"]}
    assert done and all(
        q["excess"] == pytest.approx(done[q["quarter"]]) for q in b if q["quarter"] in done
    )


def test_same_inputs_give_identical_output():
    assert run(*panel()) == run(*panel())


def test_an_industry_with_too_few_liquid_stocks_is_left_out_and_named():
    close, traded, sector = panel()
    traded.loc[:, [c for c, s in sector.items() if s == "Mid"][:3]] = (
        1.0  # three of its six stocks are illiquid
    )
    out = run(close, traded, sector)
    assert "Mid" not in [g["name"] for g in out["industries"]]
    assert out["skipped"] == [{"name": "Mid", "stocks": 3}]


def test_too_little_history_gives_none():
    close, traded, sector = panel()
    assert run(close.iloc[:200], traded.iloc[:200], sector) is None


def test_the_summary_names_who_is_strong_who_is_weak_and_who_is_consistent():
    out = run(*panel())
    s = it.summarise(out)
    assert "Up" in s.split("Weak (")[0] and "Worse" in s.split("Weak (")[1]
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
    g = {x["name"]: x for x in run(close, traded, sector)["industries"]}["Meh"]
    assert g["rs"]["m6"] > 0 > g["rs"]["m3"] and g["phase"] == "Fading"


def test_groups_may_overlap_and_the_market_is_the_universe_not_the_groups():
    """A 'Bank' group that holds all of 'Up' plus 'Worse' (overlap) is measured against the whole universe; the market median does not double count."""
    close, traded, sector = panel()
    members = {
        "Up": [i for i, g in sector.items() if g == "Up"],
        "Worse": [i for i, g in sector.items() if g == "Worse"],
    }
    members["Both"] = members["Up"] + members["Worse"]
    out = it.analyse(close, traded, members, list(sector))
    g = {x["name"]: x for x in out["industries"]}
    assert (
        set(g) == {"Up", "Worse", "Both"}
        and g["Up"]["rs"]["m6"] > g["Both"]["rs"]["m6"] > g["Worse"]["rs"]["m6"]
    )
    same = it.analyse(close, traded, {k: members[k] for k in ("Up", "Worse")}, list(sector))
    assert {x["name"]: x for x in same["industries"]}["Up"]["rs"] == g["Up"][
        "rs"
    ]  # adding an overlapping group changes nobody else's figures


def test_member_strength_is_each_stocks_return_minus_the_sectors_median_so_leaders_are_positive():
    close, traded, sector = panel()
    ids = [i for i, g in sector.items() if g == "Up"]
    out = it.member_strength(close, ids)
    assert set(out) == set(ids)
    r6 = close.iloc[-1][ids] / close.iloc[-1 - 126][ids] - 1
    for i in ids:
        assert out[i]["m6"] == pytest.approx(100 * (float(r6[i]) - float(r6.median())))
    assert (
        sorted(v["m6"] for v in out.values())[0] <= 0 <= sorted(v["m6"] for v in out.values())[-1]
    )  # the median stock is zero, so some lead and some lag
    assert sorted(out, key=lambda i: -out[i]["m6"])[0] == int(r6.idxmax())
    assert {out[i]["rank6"] for i in ids} == set(range(1, len(ids) + 1))  # 1 = the leader


def test_member_strength_leaves_out_a_figure_it_cannot_work_out_and_ignores_unknown_ids():
    close, traded, sector = panel()
    ids = [i for i, g in sector.items() if g == "Up"]
    close.loc[close.index[:-100], ids[0]] = float(
        "nan"
    )  # one stock has only 100 sessions of prices
    out = it.member_strength(close, [*ids, 999999])
    assert out[ids[0]]["m12"] is None and out[ids[0]]["m3"] is not None
    assert 999999 not in out
    assert it.member_strength(close.iloc[:10], ids) == {}  # not even a month of prices
    short = it.member_strength(close.iloc[:50], ids[1:])  # a month is there, longer windows are not
    assert all(
        v["m1"] is not None and v["m6"] is None and v["rank6"] is None for v in short.values()
    )


def test_member_strength_uses_only_prices_up_to_the_last_row():
    close, traded, sector = panel()
    ids = [i for i, g in sector.items() if g == "Up"]
    cut = len(close) - 30
    early = it.member_strength(close.iloc[:cut], ids)
    again = it.member_strength(close.iloc[:cut].copy(), ids)
    assert early == again and early != it.member_strength(
        close, ids
    )  # later prices change only the later answer
