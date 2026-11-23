# ruff: noqa: E731, E741
# ruff: noqa: E501, E741
"""Baseline diagnostics (2026-11-20): does the universe/benchmark itself pay, does plain momentum work in our data, and does the EMA/MACD/RSI rule add anything over them? RESEARCH ONLY.

Five portfolios through ONE engine (study_trend_cross_deep.simulate): same liquid universe (20d turnover >= Rs 5 cr, outside corporate-action windows), Rs 10,00,000, N slots, next-open fills,
DB-schedule charges + slippage at slot size, daily mark-to-market, idle cash earns 0. DEV DATA ONLY (bars before 2025-01-01; the protected holdout is not read).
  RANDOM    10 random liquid stocks, rebalanced monthly (percentiles over --draws seeds)
  MOM6      top 10 by 6-month return (126 sessions), monthly
  MOM12-1   top 10 by return from t-252 to t-21 (skips the latest month), monthly
  MOM20     top 10 by 20-session return, monthly
  EMA/MACD/RSI  the 'within 2' variant of study_trend_cross_deep, N=10, signals taken by highest turnover, sold on EMA9<EMA21
Monthly baselines: signal at the last session of a month, buy the next open, sell the open after the next month-end (a stock picked twice is sold and re-bought: costs counted twice, conservative).
Benchmarks over the same days: NIFTY 500 price index, monthly-rebalanced equal-weight liquid basket (the fair one), daily-rebalanced one (shown only to expose the rebalancing artefact).
Reported per portfolio: CAGR, Sharpe, max drawdown, turnover, and the mean MONTHLY excess over the monthly equal-weight basket with a 99.3% CI.
Gates are NOT collapsed into one PASS/FAIL: economic (CAGR>0), risk (Sharpe vs basket), relative (excess CI) are printed separately.
usage: study_baselines.py [--db URL] [--draws 20] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_trend_cross_deep import CAPITAL, END, FIRST, build_trades, curve_stats, signals, simulate

N_SLOTS = 10


def month_end_rows(idx: np.ndarray, r0: int) -> np.ndarray:
    """Row of the last session of each calendar month, from row r0 on."""
    pm = pd.DatetimeIndex(idx).to_period("M")
    last = np.nonzero(pm[1:] != pm[:-1])[0]
    return last[last >= r0]


def scores(C: pd.DataFrame) -> dict[str, np.ndarray]:
    """Causal momentum scores per (row, stock): only closes at or before the row are used."""
    return {
        "MOM6": (C / C.shift(126) - 1).to_numpy(),
        "MOM12-1": (C.shift(21) / C.shift(252) - 1).to_numpy(),
        "MOM20": (C / C.shift(20) - 1).to_numpy(),
    }


def monthly_trades(
    score: np.ndarray, eligible: np.ndarray, o: np.ndarray, rebal: np.ndarray, k: int
) -> dict[str, np.ndarray]:
    """Top-k eligible stocks by score at each rebalance row t: buy open t+1, sell open of the next rebalance's t+1 (T = still open at the end)."""
    T = o.shape[0]
    ts, js, xs, rk = [], [], [], []
    for n, t in enumerate(rebal):
        if t + 1 >= T:
            continue
        ok = eligible[t] & np.isfinite(score[t]) & np.isfinite(o[t + 1])
        cand = np.nonzero(ok)[0]
        pick = cand[np.argsort(-score[t, cand], kind="stable")[:k]]
        x = int(rebal[n + 1]) + 1 if n + 1 < len(rebal) else T
        ts += [int(t)] * len(pick)
        js += list(pick)
        for j in (
            pick
        ):  # a suspended stock has no open on the exit day: sell at the next session that has one
            xj = x
            while xj < T and not np.isfinite(o[xj, j]):
                xj += 1
            xs.append(xj)
        rk += list(score[t, pick])
    t_ = np.array(ts, dtype=int)
    return {
        "t": t_,
        "j": np.array(js, dtype=int),
        "eo": t_ + 1,
        "xo": np.array(xs, dtype=int),
        "rank": np.array(rk, dtype=float),
    }


def random_trades(
    eligible: np.ndarray, o: np.ndarray, rebal: np.ndarray, k: int, seed: int
) -> dict[str, np.ndarray]:
    return monthly_trades(np.random.default_rng(seed).random(o.shape), eligible, o, rebal, k)


def monthly_excess(
    eq: np.ndarray, bench: np.ndarray, dates: np.ndarray, z: float
) -> tuple[float, float, float, int]:
    """Mean monthly return difference vs the benchmark, its CI, and the number of months."""
    m = pd.DatetimeIndex(dates).to_period("M")
    a = pd.Series(eq, index=m).groupby(level=0).last().pct_change().dropna()
    b = pd.Series(bench, index=m).groupby(level=0).last().pct_change().dropna()
    d = (a - b).dropna()
    mean, se = d.mean(), d.std(ddof=1) / np.sqrt(len(d))
    return float(mean), float(mean - z * se), float(mean + z * se), len(d)


def selftest() -> None:
    rng = np.random.default_rng(1)
    T, S = 400, 12
    C = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (T, S)), axis=0)))
    idx = pd.bdate_range("2020-01-01", periods=T).values.astype("datetime64[D]")
    full = scores(C)
    for (
        name,
        s,
    ) in full.items():  # no look-ahead: a truncated panel gives the same score on the last row
        for t in (260, 300, 399):
            assert np.allclose(scores(C.iloc[: t + 1])[name][t], s[t], equal_nan=True), name
    rebal = month_end_rows(idx, 0)
    assert all(pd.Timestamp(idx[r]).month != pd.Timestamp(idx[r + 1]).month for r in rebal)
    o, elig = C.to_numpy(), np.ones((T, S), bool)
    tr = monthly_trades(full["MOM20"], elig, o, rebal, 3)
    assert (tr["eo"] == tr["t"] + 1).all() and (tr["xo"] > tr["eo"]).all()
    for t in set(tr["t"]):  # picks are exactly the top 3 by score
        assert set(tr["j"][tr["t"] == t]) == set(np.argsort(-full["MOM20"][t])[:3])
    a, b = random_trades(elig, o, rebal, 3, 7), random_trades(elig, o, rebal, 3, 7)
    assert (a["j"] == b["j"]).all(), "random picks must be reproducible by seed"
    gap = o.copy()  # a pick with no open on its exit day is sold at the next open, never at NaN
    for j in range(S):
        gap[rebal[1] + 1, j] = np.nan
    trg = monthly_trades(full["MOM20"], elig, gap, rebal, 3)
    assert np.isfinite(gap[np.minimum(trg["xo"], T - 1), trg["j"]][trg["xo"] < T]).all()
    flat = np.full((T, S), 100.0)  # engine sanity: flat prices, zero cost -> equity unchanged
    tr = monthly_trades(full["MOM20"], elig, flat, rebal, 3)
    tr["ec"] = tr["xc"] = np.zeros(len(tr["t"]))
    res = simulate(flat, flat, tr, 3, int(rebal[0]), 1000.0)
    assert abs(res["eq"][-1] - 1000.0) < 1e-9
    print(
        "selftest ok: scores causal, month-end rebalance rows, top-k picks, seeded random, flat-world equity unchanged"
    )


def main(db: str, draws: int) -> None:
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
        nifty = conn.execute(
            "SELECT trade_date, close::float8 FROM index_bar_1d WHERE symbol='NIFTY 500' AND trade_date >= '2017-01-01' AND trade_date < %s ORDER BY trade_date",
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
    print(
        f"panel {T} sessions x {len(cols)} stocks, dev data to {idx[-1]}; signals from {idx[r0]}; {sc.describe(costs)}"
    )

    # ---- benchmarks
    ny = (
        pd.Series({pd.Timestamp(a): b for a, b in nifty})
        .reindex(C.index, method="ffill")
        .to_numpy()[r0:]
    )
    bm_m, bm_d = (
        np.full(T, np.nan),
        np.full(T, np.nan),
    )  # monthly- and daily-rebalanced equal weight of the liquid stocks
    pm, last_m, lvl_m, lvl_d = pd.DatetimeIndex(idx).to_period("M"), None, 1.0, 1.0
    for r in range(r0, T):
        if pm[r] != last_m:
            mem, base, last_m, lvl0 = (
                liquid[r - 1] & np.isfinite(cff[r - 1]),
                cff[r - 1],
                pm[r],
                lvl_m,
            )
        bm_m[r] = lvl_m = lvl0 * np.nanmean(cff[r, mem] / base[mem])
        pmem = liquid[r - 1] & np.isfinite(cff[r - 1]) & np.isfinite(cff[r])
        if r > r0:
            lvl_d *= 1 + np.nanmean(cff[r, pmem] / cff[r - 1, pmem] - 1)
        bm_d[r] = lvl_d
    nif, bm_m, bm_d = ny / ny[0], bm_m[r0:] / bm_m[r0], bm_d[r0:] / bm_d[r0]
    stn, stm, std_ = (curve_stats(x, dates) for x in (nif, bm_m, bm_d))
    z = NormalDist().inv_cdf(1 - 0.05 / 8 / 2)  # ~8 looks: 4 baselines + random summaries
    print("\nBENCHMARKS")
    for nm, s in (
        ("NIFTY 500 price", stn),
        ("equal-weight liquid, MONTHLY rebalanced (fair)", stm),
        ("equal-weight liquid, DAILY rebalanced (artefact)", std_),
    ):
        print(
            f"  {nm:50s} CAGR {100 * s['cagr']:+6.1f}%  Sharpe {s['sharpe']:.2f}  maxDD {100 * s['mdd']:.1f}%"
        )

    # ---- engine runner
    rebal = month_end_rows(idx, r0)
    fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731

    def run(tr: dict[str, np.ndarray], rank: np.ndarray | None = None) -> dict:
        tr = dict(tr)
        sc.ORDER_VALUE = sc.Decimal(CAPITAL / N_SLOTS)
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
        res = simulate(o, cff, tr, N_SLOTS, r0, CAPITAL)
        eq = res["eq"][r0:] / CAPITAL
        st = curve_stats(eq, dates)
        yrs = (dates[-1] - dates[0]).astype(float) / 365.25
        st.update(
            eq=eq,
            turnover=(res["bought"] + res["sold"]) / 2 / CAPITAL / yrs / float(np.nanmean(eq)),
            trades=len(res["done"]),
        )
        return st

    def show(name: str, st: dict) -> None:
        m, lo, hi, n = monthly_excess(st["eq"], bm_m, dates, z)
        rel = "ABOVE" if lo > 0 else ("BELOW" if hi < 0 else "not separable from")
        print(
            f"  {name:14s} CAGR {100 * st['cagr']:+6.1f}%  Sharpe {st['sharpe']:5.2f}  maxDD {100 * st['mdd']:6.1f}%  turnover {st['turnover']:4.1f}x/yr  trades {st['trades']:4d} | "
            f"monthly excess vs EW basket {100 * m:+5.2f}% [{100 * lo:+5.2f},{100 * hi:+5.2f}] n={n} | economic: {'pays' if st['cagr'] > 0 else 'loses'}; "
            f"risk-adjusted: {'better' if st['sharpe'] > stm['sharpe'] else 'worse'} than basket; relative: {rel} basket"
        )

    print(f"\nPORTFOLIOS (N={N_SLOTS}, Rs {CAPITAL:,.0f}, monthly rebalance unless noted)")
    for nm, s in scores(C).items():
        show(nm, run(monthly_trades(s, liquid, o, rebal, N_SLOTS)))
    sig, nxt_dn = signals(C)
    e = sig["within 2"] & liquid
    e[:r0] = False
    tr = build_trades(e, nxt_dn, o)
    show("EMA/MACD/RSI", run(tr, np.nan_to_num(turn20.to_numpy()[tr["t"], tr["j"]])))
    rnd = [run(random_trades(liquid, o, rebal, N_SLOTS, k)) for k in range(draws)]
    cg = np.array([s["cagr"] for s in rnd])
    print(
        f"  RANDOM x{draws}: CAGR p5 {100 * np.percentile(cg, 5):+.1f}%  median {100 * np.median(cg):+.1f}%  p95 {100 * np.percentile(cg, 95):+.1f}% | Sharpe median {np.median([s['sharpe'] for s in rnd]):.2f} | "
        f"median monthly excess vs EW basket {100 * np.median([monthly_excess(s['eq'], bm_m, dates, z)[0] for s in rnd]):+.2f}%"
    )
    print(
        "\nread: RANDOM near the EW basket = the universe is fair; RANDOM far above NIFTY 500 = the universe/liquidity filter itself pays (check survivorship). A strategy only adds value if its CAGR sits outside the RANDOM p5..p95 band."
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=20)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.draws)
