# ruff: noqa: E501
"""The rank signal, the pure parts: the frozen numbers of the rule, 97 features that never look ahead, a label from the next open, the US closes joined
as of the Indian session, the jump guard, the per-year training cut and the portfolio state machine (buy the best until 20 are held, sell on the second
sell signal in a row). Stored models, the daily run and the routes are in the integration tests."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from algo.market import rank_signal as rs


def bars(
    n_days: int = 320, n_stocks: int = 32, seed: int = 1, first: str = "2019-01-01"
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(first, periods=n_days)
    out = []
    for iid in range(1, n_stocks + 1):
        c = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.02, n_days)))
        o = c * (1 + rng.normal(0, 0.004, n_days))
        h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.006, n_days)))
        lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.006, n_days)))
        v = rng.uniform(1e6, 3e6, n_days)
        out.append(pd.DataFrame({"iid": iid, "d": days, "o": o, "h": h, "l": lo, "c": c, "v": v}))
    return pd.concat(out, ignore_index=True)


def market(first: str = "2018-01-01", n: int = 600, seed: int = 2) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(first, periods=n)
    mk = pd.DataFrame(index=days)
    for s in (*rs.MARKET, *rs.US):
        mk[s] = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    return mk


def test_the_rule_is_the_frozen_one():
    assert len(rs.FEATURES) == 97 and len(set(rs.FEATURES)) == 97
    assert (rs.HORIZON, rs.MAX_POSITIONS, rs.KEEP_TOP, rs.CONFIRM, rs.PURGE) == (
        20,
        20,
        75.0,
        2,
        22,
    )
    assert (rs.MIN_PRICE, rs.MIN_ADV, rs.MIN_BARS, rs.JUMP) == (20.0, 5e7, 200, 2.5)
    assert rs.ROUNDS == 300 and rs.LGB_PARAMS == {
        "objective": "regression", "learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 5000, "feature_fraction": 0.6,
        "bagging_fraction": 0.5, "bagging_freq": 1, "lambda_l2": 10.0, "verbose": -1, "num_threads": 12, "seed": 7,
    }  # fmt: skip
    assert rs.version_of(2025) == "rank1-2025"


def test_the_table_has_the_frozen_features_in_order_and_ranks_within_the_day():
    t = rs.build_table(bars(), market(), from_day=date(2019, 1, 1))
    assert list(t.columns) == ["iid", "d", *rs.FEATURES, "close", "y", "q"]
    assert (t.groupby("d").iid.size() >= rs.MIN_STOCKS).all()
    assert t.groupby("d").iid.size().min() == 32  # every stock is liquid here, once it has 200 bars
    assert (
        t.d.min() == pd.bdate_range("2019-01-01", periods=200)[-1]
    )  # the 200th bar is the first in the universe
    assert t.q.dropna().between(0, 1).all() and t.cs_r5.dropna().between(0, 1).all()
    assert t.y.isna().groupby(t.d).all().iloc[-21:].all()  # the last 21 sessions have no label yet


def test_no_feature_looks_ahead_and_the_label_starts_at_the_next_open():
    b = bars(n_days=300, n_stocks=1)
    mret = pd.Series(0.0, index=b.d)
    f = rs.stock_features(b, mret)
    k = 260
    later = b.copy()
    later.loc[k + 1 :, ["o", "h", "l", "c", "v"]] *= np.linspace(1.5, 3, 300 - k - 1)[
        :, None
    ]  # change everything after day k
    g = rs.stock_features(later, mret)
    cols = [c for c in rs.FEATURES if c in f.columns]
    pd.testing.assert_series_equal(f.loc[k, cols], g.loc[k, cols], check_names=False)
    assert f.loc[k, "y"] == pytest.approx(b.o[k + 21] / b.o[k + 1] - 1)
    assert g.loc[k, "y"] != f.loc[k, "y"]  # the label is the future: it does change


def test_a_long_suspension_has_no_label_and_the_age_counts_the_whole_history():
    b = bars(n_days=300, n_stocks=1)
    b.loc[150:, "d"] = b.loc[150:, "d"] + pd.Timedelta(
        days=120
    )  # four months without trading after bar 150
    f = rs.stock_features(b, pd.Series(0.0, index=b.d))
    assert f.loc[140, "y"] != f.loc[140, "y"]  # NaN: the 20 sessions span the gap
    assert f.loc[200, "y"] == f.loc[200, "y"]
    assert f.age.iloc[-1] == pytest.approx(np.log1p(300))
    assert rs.stock_features(b, pd.Series(0.0, index=b.d), before=400).age.iloc[0] == pytest.approx(
        np.log1p(401)
    )
    assert rs.stock_features(b, pd.Series(0.0, index=b.d), before=900).age.iloc[0] == pytest.approx(
        np.log1p(500)
    )  # capped


def test_a_window_with_the_bar_count_from_the_whole_history_gives_the_same_table():
    b, mk = bars(n_days=900, n_stocks=32), market(n=1100)
    full = rs.build_table(b, mk, from_day=date(2019, 1, 1))
    day = pd.bdate_range("2019-01-01", periods=900)[860].date()
    part = rs.build_table(b, mk, from_day=date(2019, 1, 1), score_from=day)
    a = full[full.d >= pd.Timestamp(day)].reset_index(drop=True)
    p = part[part.d >= pd.Timestamp(day)].reset_index(drop=True)
    assert len(a) == len(p) > 0
    for c in rs.FEATURES:
        np.testing.assert_allclose(
            a[c].astype(float), p[c].astype(float), rtol=1e-5, atol=1e-6, err_msg=c
        )


def test_too_few_bars_give_an_empty_table():
    t = rs.build_table(bars(n_days=50), market())
    assert t.empty and list(t.columns) == ["iid", "d", *rs.FEATURES, "close", "y", "q"]


def test_a_one_day_jump_drops_the_older_history():
    b = bars(n_days=30, n_stocks=2)
    k = b.index[(b.iid == 1)][10]
    b.loc[(b.iid == 1) & (b.index < k), ["o", "h", "l", "c"]] *= (
        10  # before day 10 the prices are ten times too high
    )
    out = rs.clean(b)
    assert out[out.iid == 1].d.min() == b.loc[k, "d"] and (out.iid == 2).sum() == 30


def test_the_us_close_of_the_same_calendar_day_is_used_and_a_us_holiday_carries_the_last_one():
    mk = market(n=300)
    days = pd.DatetimeIndex([mk.index[250], mk.index[251]])
    mk.loc[mk.index[251], list(rs.US)] = np.nan  # a US holiday on the second day
    u = rs.us_features(mk, days)
    assert u.loc[days[0], "vixus"] == pytest.approx(mk.loc[days[0], "VIXUS"])
    assert u.loc[days[1], "vixus"] == pytest.approx(mk.loc[days[0], "VIXUS"])


def test_each_years_model_is_trained_before_1_january_less_22_sessions():
    days = pd.bdate_range("2018-01-01", "2020-12-31").to_numpy()
    cut = rs.train_cut(days, 2020)
    assert cut == pd.Timestamp(days[np.searchsorted(days, np.datetime64("2020-01-01")) - 22])
    assert rs.train_cut(days, 2018) is None  # nothing before the year


def test_a_model_needs_enough_rows():
    t = rs.build_table(bars(n_days=260), market(), from_day=date(2019, 1, 1))
    model, n = rs.fit(t, pd.Timestamp("2030-01-01"))
    assert model is None and n == t.q.notna().sum()
    model, n = rs.fit(
        t, pd.Timestamp("2030-01-01"), {"min_data_in_leaf": 20, "num_threads": 1}, rounds=5
    )
    assert model is not None
    s = rs.score(model, t)
    assert (
        list(s.columns) == ["day", "iid", "score", "rank_pct"]
        and (s.groupby("day").rank_pct.max() >= 95).all()
    )  # a tie at the top averages its ranks


def ranked(scores: dict[int, float]) -> pd.DataFrame:
    df = pd.DataFrame({"iid": list(scores), "score": list(scores.values())})
    df["rank_pct"] = df.score.rank(pct=True) * 100
    return df


D1, D2 = date(2026, 1, 5), date(2026, 1, 6)


def test_an_empty_portfolio_buys_the_best_twenty_and_calls_the_rest_none():
    r = ranked({i: float(i) for i in range(1, 41)})
    rows, held = rs.advance(D1, r, {})
    acts = {row[0]: row[3] for row in rows}
    assert {i for i, a in acts.items() if a == "BUY"} == set(range(21, 41)) and set(held) == set(
        range(21, 41)
    )
    assert all(acts[i] == "NONE" for i in range(1, 21)) and len(rows) == 40
    assert held[40] == (D1, 0)


def test_one_sell_signal_is_a_watch_the_second_in_a_row_a_sell_and_a_day_back_inside_resets_it():
    r = ranked({i: float(i) for i in range(1, 41)})
    held = {5: (D1, 0), 6: (D1, 1), 7: (D1, 1), 40: (D1, 0)}
    rows, after = rs.advance(D2, r, held)
    by = {row[0]: row for row in rows}
    assert by[5][3:] == ("WATCH", True, D1, 1)  # ranked 12.5: outside the top 25%
    assert by[6][3:] == ("SELL", False, None, 2)  # the second in a row
    assert 6 not in after and after[5] == (D1, 1)
    assert by[40][3:] == ("HOLD", True, D1, 0)
    r2 = ranked({**{i: float(i) for i in range(1, 41)}, 7: 100.0})
    rows2, after2 = rs.advance(D2, r2, {7: (D1, 1)})
    assert {row[0]: row for row in rows2}[7][3:] == ("HOLD", True, D1, 0) and after2[7] == (
        D1,
        0,
    )  # back inside: the count starts again


def test_a_held_stock_that_left_the_universe_has_a_sell_signal_and_a_row_without_a_score():
    r = ranked({i: float(i) for i in range(1, 41)})
    rows, after = rs.advance(D2, r, {99: (D1, 0)})
    row = next(x for x in rows if x[0] == 99)
    assert row == (99, None, None, "WATCH", True, D1, 1) and after[99] == (D1, 1)
    rows, after = rs.advance(D2, r, {99: (D1, 1)})
    assert next(x for x in rows if x[0] == 99)[3] == "SELL" and 99 not in after


def test_a_full_portfolio_buys_only_into_the_slots_a_sell_frees_and_never_rebuys_the_sold_stock():
    r = ranked({i: float(i) for i in range(1, 41)})
    held = {i: (D1, 0) for i in range(21, 40)} | {
        3: (D1, 1)
    }  # 20 held; stock 3 is on its second sell signal
    rows, after = rs.advance(D2, r, held)
    buys = [x[0] for x in rows if x[3] == "BUY"]
    assert buys == [40] and len(after) == 20 and 3 not in after
    assert sum(1 for x in rows if x[0] == 3) == 1  # the sold stock appears once, as the SELL
