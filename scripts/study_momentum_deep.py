# ruff: noqa: E731, E741
# ruff: noqa: E501, E741
"""12-1 momentum deep study (2026-11-20): can its -62% drawdown be cut without losing the return, and does it combine with the EMA/MACD/RSI rule? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Owner review (verified: sound; caveat accepted: every variant below runs on the SAME development period, so these are experiments, not independent validation).
DEV DATA ONLY: bars before 2025-01-01 (config/research_holdout.json); the 2025-26 holdout is NOT read. Validation on it needs one frozen configuration, chosen from this study's output, run once.
Engine, universe, costs, next-open fills: as study_baselines.py (Rs 10,00,000, liquid = 20d turnover >= Rs 5 cr, outside corporate-action windows, DB charges + slippage at slot size, daily mark-to-market). Score MOM12-1 = close[t-21]/close[t-252]-1.
1 RANKING   (exit = replace at the next rebalance)  M10 monthly/10 slots | M20 monthly/20 | W10 weekly/10 | W20 weekly/20
2 EXITS     (monthly ranking, 10 slots, entry ranking unchanged; vacant slots refilled from the top 2N at each month-end)
            replace: sell at the next month-end rebalance | dma100: sell at the open after a close below the 100-day average | top20: sell at the open after the first month-end where the stock is outside the top 20% of the liquid ranking
3 COMBOS    A equal-weight liquid basket (monthly) | B = M10 replace | C = EMA/MACD/RSI 'within 2', 10 slots, turnover-ranked | D = 50% capital in B + 50% in C (two sleeves, never rebalanced between them)
            E = C's entries and exits, but the free slots go to the highest MOM12-1 first (momentum ranking, indicator confirmation)
Reported per portfolio (no single PASS/FAIL): CAGR, Sharpe, maxDD, recovery days after the max drawdown, calendar-year returns, rolling 12-month excess vs the basket (share of months > 0, worst), worst 12-month return,
rolling 36-month CAGR (min / median), monthly-return correlation with the basket, mean monthly excess with a 99.3% CI (12 looks).
usage: study_momentum_deep.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import month_end_rows
from study_trend_cross_deep import CAPITAL, END, FIRST, build_trades, curve_stats, signals, simulate

TOP = 0.2


def week_end_rows(idx: np.ndarray, r0: int) -> np.ndarray:
    """Row of the last session of each calendar week, from row r0 on."""
    pw = pd.DatetimeIndex(idx).to_period("W")
    last = np.nonzero(pw[1:] != pw[:-1])[0]
    return last[last >= r0]


def mom12_1(C: pd.DataFrame) -> np.ndarray:
    return (C.shift(21) / C.shift(252) - 1).to_numpy()


def held_trades(
    score: np.ndarray,
    eligible: np.ndarray,
    o: np.ndarray,
    rebal: np.ndarray,
    k: int,
    rule: str,
    pct: np.ndarray | None = None,
    below: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Candidates at each rebalance row t (top k, or top 2k when positions can outlive the period), bought at the open t+1; the engine skips held names and fills only free slots.
    rule: replace = sold at the next rebalance's open | dma100 = open after the first close below the 100-day average | top20 = open after the first later rebalance where pct (rank percentile) > TOP or missing."""
    T = o.shape[0]
    ts, js, xs, rk = [], [], [], []
    for n, t in enumerate(rebal):
        if t + 1 >= T:
            continue
        ok = eligible[t] & np.isfinite(score[t]) & np.isfinite(o[t + 1])
        if rule == "dma100":
            ok &= ~below[t]
        cand = np.nonzero(ok)[0]
        for j in cand[
            np.argsort(-score[t, cand], kind="stable")[: k if rule == "replace" else 2 * k]
        ]:
            if rule == "replace":
                x = int(rebal[n + 1]) + 1 if n + 1 < len(rebal) else T
            elif rule == "dma100":
                hit = np.nonzero(below[t + 1 :, j])[0]
                x = t + 1 + int(hit[0]) + 1 if len(hit) else T
            else:
                x = T
                for m in range(n + 1, len(rebal)):
                    if (
                        not pct[rebal[m], j] <= TOP
                    ):  # outside the top group, or no rank (suspended / illiquid)
                        x = int(rebal[m]) + 1
                        break
            while x < T and not np.isfinite(
                o[x, j]
            ):  # suspended on the exit day: next session with an open
                x += 1
            ts.append(int(t))
            js.append(int(j))
            xs.append(min(x, T))
            rk.append(float(score[t, j]))
    t_ = np.array(ts, dtype=int)
    return {
        "t": t_,
        "j": np.array(js, dtype=int),
        "eo": t_ + 1,
        "xo": np.array(xs, dtype=int),
        "rank": np.array(rk),
    }


def rank_pct(score: np.ndarray, eligible: np.ndarray) -> np.ndarray:
    """Row-wise rank percentile among eligible stocks (best = smallest); NaN where not eligible."""
    return (
        pd.DataFrame(np.where(eligible, score, np.nan))
        .rank(axis=1, ascending=False, pct=True)
        .to_numpy()
    )


def curve_report(eq: np.ndarray, bm: np.ndarray, dates: np.ndarray, z: float) -> tuple[str, str]:
    s = curve_stats(eq, dates)
    ser, b = (
        pd.Series(eq, index=pd.DatetimeIndex(dates)),
        pd.Series(bm, index=pd.DatetimeIndex(dates)),
    )
    mo, bo = (x.groupby(x.index.to_period("M")).last() for x in (ser, b))
    r12, x12 = mo.pct_change(12).dropna(), (mo.pct_change(12) - bo.pct_change(12)).dropna()
    c36 = ((mo / mo.shift(36)) ** (1 / 3) - 1).dropna()
    mr, md = mo.pct_change().dropna(), (mo.pct_change() - bo.pct_change()).dropna()
    me, se = md.mean(), md.std(ddof=1) / np.sqrt(len(md))
    dd = ser / ser.cummax() - 1
    tro = dd.idxmin()
    peak = ser[:tro].idxmax()
    back = ser[tro:][ser[tro:] >= ser[peak]]
    rec = f"{(back.index[0] - tro).days}d" if len(back) else "NOT recovered"
    yr = ser.groupby(ser.index.year).last()
    yrs = " ".join(
        f"{y}:{100 * v:+.0f}%" for y, v in (yr / np.r_[1.0, yr.to_numpy()[:-1]] - 1).items()
    )
    l1 = f"CAGR {100 * s['cagr']:+6.1f}%  Sharpe {s['sharpe']:4.2f}  maxDD {100 * s['mdd']:6.1f}%  recovery {rec}  corr(basket) {mr.corr(bo.pct_change().dropna()):.2f}  monthly excess {100 * me:+5.2f}% [{100 * (me - z * se):+5.2f},{100 * (me + z * se):+5.2f}]"
    l2 = f"{'':16s}years {yrs} | 12m excess >0 in {100 * (x12 > 0).mean():.0f}% of months, worst {100 * x12.min():+.0f}% | worst 12m {100 * r12.min():+.0f}% | 36m CAGR min {100 * c36.min():+.0f}% median {100 * c36.median():+.0f}%"
    return l1, l2


def selftest() -> None:
    T, S = 300, 3
    o = np.full((T, S), 100.0)
    rebal = np.array([50, 100, 150, 200, 250])
    elig, score = np.ones((T, S), bool), np.tile(np.array([3.0, 2.0, 1.0]), (T, 1))
    pct = rank_pct(score, elig)
    assert np.allclose(pct[0], [1 / 3, 2 / 3, 1.0])
    # replace: stock 0 bought at open 51, sold at the open after the next rebalance (101)
    tr = held_trades(score, elig, o, rebal, 1, "replace")
    assert (
        list(tr["j"][tr["t"] == 50]) == [0]
        and tr["xo"][tr["t"] == 50][0] == 101
        and tr["xo"][tr["t"] == 250][0] == T
    )
    # dma100: close below the average from row 120 on -> sold at the open of row 121
    below = np.zeros((T, S), bool)
    below[120:, 0] = True
    tr = held_trades(score, elig, o, rebal, 1, "dma100", below=below)
    assert tr["xo"][(tr["t"] == 50) & (tr["j"] == 0)][0] == 121
    assert not ((tr["t"] >= 150) & (tr["j"] == 0)).any(), (
        "no entry while the close is below the 100-day average"
    )
    # top20: stock 0 has percentile 1/3 > 20% -> sold at the first later rebalance; with percentile 0.1 everywhere it is held to the end
    tr = held_trades(score, elig, o, rebal, 1, "top20", pct=pct)
    assert tr["xo"][(tr["t"] == 50) & (tr["j"] == 0)][0] == 101
    pct2 = pct.copy()
    pct2[:, 0] = 0.1
    tr = held_trades(score, elig, o, rebal, 1, "top20", pct=pct2)
    assert tr["xo"][(tr["t"] == 50) & (tr["j"] == 0)][0] == T
    gap = o.copy()
    gap[101, 0] = np.nan  # suspended on the exit day: next session with an open
    assert held_trades(score, elig, gap, rebal, 1, "replace")["xo"][0] == 102
    # no look-ahead in the score; the report runs on a toy curve that recovers
    rng = np.random.default_rng(2)
    C = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (400, 4)), axis=0)))
    for t in (300, 399):
        assert np.allclose(mom12_1(C.iloc[: t + 1])[t], mom12_1(C)[t], equal_nan=True)
    dates = pd.bdate_range("2020-01-01", periods=900).values.astype("datetime64[D]")
    eq = np.r_[np.linspace(1, 2, 300), np.linspace(2, 1.2, 100), np.linspace(1.2, 2.5, 500)]
    l1, _ = curve_report(eq, np.linspace(1, 2, 900), dates, 3.0)
    assert "recovery" in l1 and "NOT" not in l1
    assert (
        week_end_rows(dates, 0)[0] == 2
    )  # 2020-01-01 is a Wednesday: the first week ends on the Friday, row 2
    print(
        "selftest ok: replace/dma100/top20 exits, no entry below the average, suspended exit day, rank percentiles, causal score, report, week ends"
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
        tr: dict[str, np.ndarray],
        n_slots: int,
        capital: float = CAPITAL,
        rank: np.ndarray | None = None,
    ) -> np.ndarray:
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
        eq = simulate(o, cff, tr, n_slots, r0, capital)["eq"][r0:]
        assert np.isfinite(eq).all(), "NaN equity: an exit has no price"
        return eq / CAPITAL

    def show(name: str, eq: np.ndarray) -> None:
        l1, l2 = curve_report(eq, bm, dates, z)
        print(f"  {name:14s} {l1}\n{l2}")

    score = mom12_1(C)
    pct = rank_pct(score, liquid)
    below = (C < C.rolling(100, min_periods=80).mean()).to_numpy()
    mrows, wrows = month_end_rows(idx, r0), week_end_rows(idx, r0)

    print("\nBASKET (equal weight liquid, monthly)")
    show("A basket", bm)
    print("\n1 RANKING (exit = replace)")
    eqs = {}
    for nm, rb, k in (
        ("M10", mrows, 10),
        ("M20", mrows, 20),
        ("W10", wrows, 10),
        ("W20", wrows, 20),
    ):
        eqs[nm] = run(held_trades(score, liquid, o, rb, k, "replace"), k)
        show(nm, eqs[nm])
    print("\n2 EXITS (monthly ranking, 10 slots)")
    show("replace", eqs["M10"])
    for nm, kw in (("dma100", {"below": below}), ("top20", {"pct": pct})):
        show(nm, run(held_trades(score, liquid, o, mrows, 10, nm, **kw), 10))
    print("\n3 COMBOS")
    sig, nxt_dn = signals(C)
    e = sig["within 2"] & liquid
    e[:r0] = False
    tr = build_trades(e, nxt_dn, o)
    turn_rank = np.nan_to_num(turn20.to_numpy()[tr["t"], tr["j"]])
    show("B momentum", eqs["M10"])
    show("C EMA/MACD/RSI", run(tr, 10, rank=turn_rank))
    half_b = run(held_trades(score, liquid, o, mrows, 10, "replace"), 10, CAPITAL / 2)
    half_c = run(tr, 10, CAPITAL / 2, rank=turn_rank)
    show("D 50/50", half_b + half_c)
    show("E mom-ranked", run(tr, 10, rank=np.nan_to_num(score[tr["t"], tr["j"]], nan=-9.0)))
    print(
        "\n4 FROZEN CANDIDATE (owner's choice 2026-11-20, added after sections 1-3): monthly ranking, 20 slots, dma100 exit; dev data only"
    )
    show("M20 dma100", run(held_trades(score, liquid, o, mrows, 20, "dma100", below=below), 20))
    print(
        "\nread: all variants share one development period: a variant that looks better is a candidate for ONE frozen run on 2025-26, not a result."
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
