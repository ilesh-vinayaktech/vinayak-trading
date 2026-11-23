# ruff: noqa: E731, E741
# ruff: noqa: E501, E741
"""Portfolio mix study (2026-11-20): can momentum selection + a trend exit + exposure management give a diversified, capital-efficient portfolio with acceptable drawdown? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Owner question (pasted 2026-11-20): not which indicator has the highest CAGR, but whether the components make a repeatable portfolio. Verified against our results: the trend exit has the best evidence, momentum selection is a lead (CI includes 0),
indicator timing has NO selection alpha (its low drawdown came with lower exposure), so it is tested here as an exposure rule, not assumed to work.
DEV DATA ONLY (before 2025-01-01, asserted). Engine, universe, costs, next-open fills, monthly rebalance: as study_momentum_deep.py. Exactly THREE portfolios beyond the basket (every extra variant is another try on the same data):
  P1 MOMENTUM   12-1 momentum, top 20 by score at each month-end, 20 slots, sold at the open after a close under the 100-day average (the frozen candidate, monthly form)
  P2 + MARKET   P1 with the pre-registered market breadth rule (algo.factory.preregistered MARKET_IN/OUT, round priors, not tuned): no new buys while under 50% of liquid stocks are above their own 200-day average; sell everything
                (open after the close) when under 40%; buying resumes only at 50% or more
  P3 50/50 MIX  half the capital in P1, half in the EMA/MACD/RSI 'within 2' rule (10 slots, turnover-ranked, sold on EMA9<EMA21); two sleeves, never rebalanced between them
Reported (no single PASS/FAIL): the study_momentum_deep report (CAGR, Sharpe, maxDD, recovery, calendar years, rolling 12m excess, worst 12m, 36m CAGR, correlation, monthly excess CI over the equal-weight basket, 12 looks)
plus CAPITAL EFFICIENCY: mean exposure, mean cash, time under 20% invested, turnover per year, and CAGR per unit of mean exposure (return on the capital actually deployed; idle cash earns 0).
Out-of-sample: none inside this script (one development period). The 2025-26 data is not read; forward paper trading is the clean evidence.
usage: study_portfolio_mix.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import month_end_rows
from study_momentum_deep import curve_report, held_trades, mom12_1
from study_trend_cross_deep import CAPITAL, END, FIRST, build_trades, curve_stats, signals, simulate

MARKET_IN, MARKET_OUT = 50.0, 40.0  # mirrors algo.factory.preregistered


def market_masks(breadth: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(may_buy, must_sell) per row from the breadth in percent: buy only at >= MARKET_IN, sell everything under MARKET_OUT. NaN breadth: no buying, no forced selling."""
    with np.errstate(invalid="ignore"):
        return breadth >= MARKET_IN, breadth < MARKET_OUT


def efficiency(
    eq: np.ndarray, expo: np.ndarray, dates: np.ndarray, turnover: float
) -> dict[str, float]:
    mean_expo = float(np.nanmean(expo))
    return {
        "exposure": mean_expo,
        "cash": 1 - mean_expo,
        "under20": float(np.nanmean(expo < 0.2)),
        "turnover": turnover,
        "per_exposure": curve_stats(eq, dates)["cagr"] / mean_expo,
    }


def selftest() -> None:
    T, S = 300, 3
    o = np.full((T, S), 100.0)
    rebal = np.array([50, 100, 150, 200, 250])
    elig, score = np.ones((T, S), bool), np.tile(np.array([3.0, 2.0, 1.0]), (T, 1))
    breadth = np.full(T, 60.0)
    breadth[120:130] = 35.0  # market under 40% for ten sessions
    breadth[150] = 45.0  # between the two limits at a rebalance: no new buys
    breadth[250] = np.nan
    may_buy, must_sell = market_masks(breadth)
    assert (
        may_buy[0]
        and not may_buy[150]
        and not may_buy[250]
        and must_sell[125]
        and not must_sell[250]
    )
    below = np.zeros((T, S), bool) | must_sell[:, None]
    tr = held_trades(score, elig & may_buy[:, None], o, rebal, 1, "dma100", below=below)
    assert tr["xo"][(tr["t"] == 50) & (tr["j"] == 0)][0] == 121, (
        "everything is sold at the open after breadth first falls under the limit"
    )
    assert not np.isin(tr["t"], [150, 250]).any(), (
        "no entry when breadth is between the limits or unknown"
    )
    assert (tr["t"] == 200).any(), "buying resumes once breadth is back above the entry limit"
    # capital efficiency arithmetic: a curve rising 1 -> 2 while invested half the time
    dates = pd.bdate_range("2020-01-01", periods=600).values.astype("datetime64[D]")
    eq = np.linspace(1, 2, 600)
    expo = np.r_[np.full(300, 1.0), np.zeros(300)]
    ef = efficiency(eq, expo, dates, 0.0)
    assert (
        abs(ef["per_exposure"] - curve_stats(eq, dates)["cagr"] / 0.5) < 1e-12
        and ef["under20"] == 0.5
        and ef["cash"] == 0.5
    )
    print(
        "selftest ok: market rule masks, forced exit, no entry between the limits or on unknown breadth, re-entry, capital-efficiency arithmetic"
    )


def main(db: str) -> None:
    import psycopg
    import study_common as sc
    from study_common import BARS, Costs

    from algo.research import next_session_features as ns

    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8, volume::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (END,),
        ).fetchall()
        acts = conn.execute(
            "SELECT instrument_id, ex_date, kind, amount::float8 FROM corporate_action WHERE ex_date >= '2018-01-01' AND ex_date < %s",
            (END,),
        ).fetchall()
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "c", "v"])
    d["d"] = pd.to_datetime(d["d"])
    O, C, V = (d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "c", "v"))
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    T = len(C)
    o, c, v = (x.to_numpy(float) for x in (O, C, V))
    cff = C.ffill().to_numpy(float)
    _, bad = ns.corporate_action_masks(C.index.values, cols, acts)
    turn20 = (C * V).rolling(20, min_periods=15).mean()
    liquid = (turn20 / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    r0 = int(np.searchsorted(idx, np.datetime64(FIRST)))
    dates = idx[r0:]
    assert idx[-1] < np.datetime64(END), "holdout must not be read"
    print(
        f"panel {T} sessions x {len(cols)} stocks, dev data to {idx[-1]}; signals from {idx[r0]}; {sc.describe(costs)}"
    )

    bm = np.full(T, np.nan)  # monthly-rebalanced equal-weight basket of the liquid stocks
    pm, last_m, lvl = pd.DatetimeIndex(idx).to_period("M"), None, 1.0
    for r in range(r0, T):
        if pm[r] != last_m:
            mem, base, last_m, lvl0 = (
                liquid[r - 1] & np.isfinite(cff[r - 1]),
                cff[r - 1],
                pm[r],
                lvl,
            )
        bm[r] = lvl = lvl0 * np.nanmean(cff[r, mem] / base[mem])
    bm = bm[r0:] / bm[r0]
    z = NormalDist().inv_cdf(1 - 0.05 / 12 / 2)

    fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731

    def run(
        tr: dict[str, np.ndarray], n_slots: int, capital: float, rank: np.ndarray | None = None
    ) -> dict:
        tr = dict(tr)
        sc.ORDER_VALUE = sc.Decimal(capital / n_slots)
        slip = lambda t: (
            np.minimum(5 + 500 * float(sc.ORDER_VALUE) / np.maximum(t, 1.0), 1000) / 1e4
        )  # noqa: E731
        costs._cache.clear()
        xo_ = np.minimum(tr["xo"], T - 1)
        tr["ec"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "BUY") for a in tr["eo"]]
        ) + slip(fl(o[tr["eo"], tr["j"]] * v[tr["eo"], tr["j"]]))
        tr["xc"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "SELL") for a in xo_]
        ) + slip(fl(o[xo_, tr["j"]] * v[xo_, tr["j"]]))
        if rank is not None:
            tr["rank"] = rank
        res = simulate(o, cff, tr, n_slots, r0, capital)
        eq = res["eq"][r0:] / CAPITAL
        assert np.isfinite(eq).all(), "NaN equity: an exit has no price"
        return {"eq": eq, "expo": res["exposure"][r0:], "traded": res["bought"] + res["sold"]}

    def show(name: str, eq: np.ndarray, expo: np.ndarray, traded: float) -> None:
        l1, l2 = curve_report(eq, bm, dates, z)
        yrs = (dates[-1] - dates[0]).astype(float) / 365.25
        ef = efficiency(eq, expo, dates, traded / 2 / CAPITAL / yrs / float(np.nanmean(eq)))
        print(
            f"  {name:14s} {l1}\n{l2}\n{'':16s}capital: exposure {100 * ef['exposure']:.0f}%  cash {100 * ef['cash']:.0f}%  under 20% invested {100 * ef['under20']:.0f}% of days  turnover {ef['turnover']:.1f}x/yr  CAGR per unit of exposure {100 * ef['per_exposure']:+.1f}%"
        )

    score = mom12_1(C)
    mrows = month_end_rows(idx, r0)
    below = (C < C.rolling(100, min_periods=80).mean()).to_numpy()
    above200 = ((C > C.rolling(200, min_periods=150).mean()).to_numpy()) & liquid
    breadth = np.where(
        liquid.sum(1) > 0, 100 * above200.sum(1) / np.maximum(liquid.sum(1), 1), np.nan
    )
    may_buy, must_sell = market_masks(breadth)

    print("\nBASKET (equal weight liquid, monthly)")
    show("A basket", bm, np.ones(len(bm)), 0.0)
    print("\nP1 MOMENTUM (20 slots, 100-day exit)")
    p1 = run(held_trades(score, liquid, o, mrows, 20, "dma100", below=below), 20, CAPITAL)
    show("P1", p1["eq"], p1["expo"], p1["traded"])
    print("\nP2 P1 + MARKET BREADTH RULE (buy only at >= 50% above 200d, sell all under 40%)")
    p2 = run(
        held_trades(
            score,
            liquid & may_buy[:, None],
            o,
            mrows,
            20,
            "dma100",
            below=below | must_sell[:, None],
        ),
        20,
        CAPITAL,
    )
    show("P2", p2["eq"], p2["expo"], p2["traded"])
    print(
        f"  market rule: 'buy allowed' on {100 * np.nanmean(may_buy[r0:]):.0f}% of days, 'sell all' on {100 * np.nanmean(must_sell[r0:]):.0f}% of days"
    )
    print("\nP3 50/50 MIX (P1 sleeve + EMA/MACD/RSI sleeve)")
    sig, nxt_dn = signals(C)
    e = sig["within 2"] & liquid
    e[:r0] = False
    tr = build_trades(e, nxt_dn, o)
    turn_rank = np.nan_to_num(turn20.to_numpy()[tr["t"], tr["j"]])
    b = run(held_trades(score, liquid, o, mrows, 20, "dma100", below=below), 20, CAPITAL / 2)
    cc = run(tr, 10, CAPITAL / 2, rank=turn_rank)
    eq = b["eq"] + cc["eq"]
    show("P3", eq, (b["expo"] * b["eq"] + cc["expo"] * cc["eq"]) / eq, b["traded"] + cc["traded"])
    print(
        "\nread: one development period, three frozen portfolios. A lower CAGR with a smaller drawdown and a higher CAGR per unit of exposure is the capital-efficiency case; the proof is forward paper trading, not this table."
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db)
