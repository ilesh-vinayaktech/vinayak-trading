# ruff: noqa: E501, E741
"""Rise odds as a portfolio (2026-11-22): do the stored 5-session scores make money as a real slot portfolio with next-open fills and real costs? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
DEV ONLY: stored scores (kind 'rel', horizon 5; walk-forward models on Kite bars) of 2023-01-02 .. 2024-12-31 and bars before 2025-01-01 (config/research_holdout.json). The 2025-26 holdout is NOT read.
Rules (same engine, costs, fills as study_baselines / study_trend_cross_deep.simulate; Rs 10,00,000; idle cash earns 0):
  signal   every day t after the close: candidates = stocks scored with pct >= 95 (top 5%), ranked by pct then model probability
  entry    buy at open[t+1] for each free slot (N slots, equal slot size, a stock already held is skipped)
  exit     sell at open[t+6], i.e. a fixed 5-session hold (a suspended stock is sold at the next open that exists)
  costs    DB cost_schedule charges + slippage at the slot size (5 bps + 5 bps per 1% of the bar's traded value), per side
Variants: N = 10 and N = 20 slots (frozen; no other thresholds or holds are tried).
Controls: RANDOM x20 = same engine, N, hold and costs, but the day's candidates are ALL scored stocks in random order (isolates what the scores add); EW basket = equal-weight scored stocks, rebalanced monthly; NIFTY 500 price.
Reported per variant: CAGR, Sharpe, max drawdown, turnover per year, trades, calendar-year returns, mean exposure, monthly excess vs the EW basket with a 98.75% CI (4 looks).
Reading (frozen): a variant is a PASS only if (a) its CAGR is above the RANDOM p95 CAGR AND above the EW basket CAGR, and (b) its monthly excess vs the basket has a CI lower bound > 0. Two years in a strong market is low power: a PASS is a lead for the single holdout read, not validation.
EXTENDED RUN (--walkforward-from 2021, added 2026-11-22 BEFORE its first run, after the 2023-24 result FAILED rule (b) with too little data): same rules, N, costs, controls and PASS rule, but the scores are made INSIDE this script (the product database is not touched):
for each year Y from 2021 a model is trained with the product's own training_set/fit on rows that ended >= 2H+10 days before 1 January Y (Kite bars, rel kind, product hyper-parameters) and scores that year's days. Sample = 2021-01-04 .. 2024-12-31 (four dev years incl. the weak 2022).
The 2021 model has only about 14 months of training data (delivery data starts 2019-10), so it is thinner than the later ones. Sanity: the 2023 and 2024 calendar-year returns must come out close to the stored-score run (N=10: +43.6% / +56.7%, N=20: +36.6% / +41.3%) or the pipeline is wrong.
Also reported: calendar-year return of each variant and of the basket (the excess in each year).
DIAGNOSTIC (--sim-from DATE, --scores-cache FILE, added 2026-11-22 after the extended run FAILED its sanity check: 2023 came out +111.1% (N=10) against +43.6% in the stored-score run, 2024 matched): the same scores, but the simulation starts at DATE (scores before it are dropped), and the walk-forward scores can be cached.
Reading (frozen): starting at 2023-01-02 must reproduce the stored-score run exactly (N=10 CAGR +50.1%, N=20 +39.0%): if yes the pipeline is right and the 2023 gap is START-DATE dependence of a concentrated portfolio (then the result is judged over several start days: the median, not the best, counts); if no, there is a bug and the extended result is void.
usage: study_rise_odds_portfolio.py [--db URL] [--draws N] [--walkforward-from YEAR] [--sim-from DATE] [--scores-cache FILE] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import monthly_excess
from study_trend_cross_deep import curve_stats, simulate

CAPITAL, END, HOLD, THR = 1_000_000.0, "2025-01-01", 5, 95.0


def trade_table(
    pct: np.ndarray, prob: np.ndarray, o: np.ndarray, hold: int = HOLD
) -> dict[str, np.ndarray]:
    """One row per scored (day t, stock j) with a next-open to open[t+hold+1] round trip: t, j, eo = t+1, xo (a suspended stock is sold at the next open that exists), pct, prob."""
    T = o.shape[0]
    t, j = np.nonzero(np.isfinite(pct))
    ok = (t + 1 < T) & np.isfinite(o[np.minimum(t + 1, T - 1), j])
    t, j = t[ok], j[ok]
    xo = t + 1 + hold
    while (
        True
    ):  # a missing open on the exit day: the next session that has one (T = still open at the end)
        m = (xo < T) & ~np.isfinite(o[np.minimum(xo, T - 1), j])
        if not m.any():
            break
        xo = np.where(m, xo + 1, xo)
    return {
        "t": t,
        "j": j,
        "eo": t + 1,
        "xo": np.minimum(xo, T),
        "pct": pct[t, j],
        "prob": prob[t, j],
    }


def selftest() -> None:
    rng = np.random.default_rng(4)
    T, S = 60, 8
    o = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, (T, S)), axis=0))
    pct = np.where(rng.random((T, S)) < 0.5, rng.uniform(0, 100, (T, S)), np.nan)
    tr = trade_table(pct, rng.random((T, S)), o)
    assert (tr["eo"] == tr["t"] + 1).all() and (
        tr["xo"][tr["xo"] < T] == tr["eo"][tr["xo"] < T] + HOLD
    ).all()
    gap = o.copy()
    gap[10, :] = np.nan  # no open on day 10: a trade due out then is sold on day 11
    assert (trade_table(pct, rng.random((T, S)), gap)["xo"] != 10).all()
    flat = np.full((T, S), 100.0)  # engine sanity: flat prices, zero cost -> equity unchanged
    tr = trade_table(pct, rng.random((T, S)), flat)
    top = tr["pct"] >= THR
    sel = {k: v[top] for k, v in tr.items()} | {
        "rank": tr["pct"][top],
        "ec": np.zeros(top.sum()),
        "xc": np.zeros(top.sum()),
    }
    res = simulate(flat, flat, sel, 3, 0, 1000.0)
    assert abs(res["eq"][-1] - 1000.0) < 1e-9
    yr = year_returns(np.array([1.0, 1.1, 1.21, 1.21]), np.array([2021, 2021, 2022, 2022]))
    assert abs(yr[2021] - 0.1) < 1e-9 and abs(yr[2022] - 0.1) < 1e-9, (
        "calendar-year returns chain from the previous year's last value"
    )
    print(
        "selftest ok: trade table = next open to open[t+6], suspended exit moves on, flat world leaves equity unchanged"
    )


def walk_forward_scores(conn, first_year: int) -> pd.DataFrame:  # type: ignore[no-untyped-def]
    """(day, iid, pct, prob) of every liquid stock on every day from 1 Jan `first_year` to 2024-12-31, each year scored by a model trained only on rows that ended before it (the product's code, in memory)."""
    from datetime import date

    from algo.market import rise_odds as ro

    p = ro.load_panel(conn, ro.HISTORY_FROM, date(2024, 12, 31))
    feats = ro.features(p)
    parts = []
    for year in range(first_year, 2025):
        X, y = ro.training_set(p, feats, ro.load_splits(conn), date(year, 1, 1), kind="rel")
        model = ro.fit(X, y)
        days = [d for d in p.close.index if date(year, 1, 1) <= d <= date(year, 12, 31)]
        part = ro.score_range(model, p, feats, days, kind="rel")
        print(
            f"  model for {year}: trained on {len(y):,} rows, scored {len(part):,} stock-days",
            flush=True,
        )
        parts.append(part[["day", "iid", "pct", "prob"]])
    return pd.concat(parts, ignore_index=True)


def year_returns(eq: np.ndarray, years: np.ndarray) -> dict[int, float]:
    """Calendar-year return of an equity curve (the first year starts from the curve's first value)."""
    out, prev = {}, 1.0
    for y in sorted(set(years)):
        last = float(eq[years == y][-1])
        out[int(y)], prev = last / prev - 1, last
    return out


def main(
    db: str,
    draws: int,
    wf: int | None = None,
    sim_from: str | None = None,
    cache: str | None = None,
) -> None:
    import psycopg
    import study_common as sc
    from study_common import BARS, Costs

    start = f"{(wf or 2023) - 1}-10-01"  # bars from here: a couple of months before the first scored day
    with psycopg.connect(db) as conn:
        if wf:
            if cache and Path(cache).exists():
                sco = pd.read_pickle(cache)
            else:
                sco = walk_forward_scores(conn, wf)
                if cache:
                    sco.to_pickle(cache)
        else:
            sco = pd.DataFrame(
                conn.execute(
                    "SELECT day, instrument_id, pct::float8, prob::float8 FROM rise_odds WHERE kind='rel' AND horizon=5 AND day >= '2023-01-02' AND day < %s",
                    (END,),
                ).fetchall(),
                columns=["day", "iid", "pct", "prob"],
            )
        b = pd.DataFrame(
            conn.execute(
                "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8, volume::float8"
                f" FROM {BARS} WHERE source='kite' AND ts >= %s::date AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
                (start, END),
            ).fetchall(),
            columns=["iid", "d", "o", "c", "v"],
        )
        nifty = conn.execute(
            "SELECT trade_date, close::float8 FROM index_bar_1d WHERE symbol='NIFTY 500' AND trade_date >= %s::date AND trade_date < %s ORDER BY trade_date",
            (start, END),
        ).fetchall()
        costs = Costs(conn)
    b["d"] = pd.to_datetime(b["d"])
    O, C, V = (b.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "c", "v"))
    idx, T = O.index.values.astype("datetime64[D]"), len(O)
    o, v = O.to_numpy(float), V.to_numpy(float)
    cff = C.ffill().to_numpy(float)
    row = {d: i for i, d in enumerate(O.index)}
    col = {j: k for k, j in enumerate(O.columns)}
    sco["day"] = pd.to_datetime(sco["day"])
    if sim_from:  # the simulation starts here: earlier scores are dropped
        sco = sco[sco["day"] >= pd.Timestamp(sim_from)]
    sco["i"], sco["j"] = sco["day"].map(row), sco["iid"].map(col)
    sco = sco.dropna(subset=["i", "j"])
    pct, prob = np.full((T, len(col)), np.nan), np.full((T, len(col)), np.nan)
    pct[sco["i"].astype(int), sco["j"].astype(int)] = sco["pct"]
    prob[sco["i"].astype(int), sco["j"].astype(int)] = sco["prob"]
    r0 = int(np.nonzero(np.isfinite(pct).any(axis=1))[0][0])
    dates = idx[r0:]
    scored = np.isfinite(pct)
    print(
        f"panel {T} sessions x {len(col)} stocks; scores {int(scored.sum()):,} from {idx[r0]} to {idx[-1]} (dev only); {sc.describe(costs)}"
    )

    ny = (
        pd.Series({pd.Timestamp(a): x for a, x in nifty})
        .reindex(O.index, method="ffill")
        .to_numpy()[r0:]
    )
    bm, pm, last_m, lvl, lvl0 = (
        np.full(T, np.nan),
        pd.DatetimeIndex(idx).to_period("M"),
        None,
        1.0,
        1.0,
    )
    for r in range(
        r0, T
    ):  # equal-weight basket of the stocks scored the day before the month began, rebalanced monthly
        if pm[r] != last_m:
            b0 = (
                r - 1 if r > r0 else r
            )  # the first month starts from the first scored day (no earlier scores exist)
            mem, base, last_m, lvl0 = (
                scored[b0] & np.isfinite(cff[b0]),
                cff[b0],
                pm[r],
                lvl,
            )
        lvl = lvl0 * np.nanmean(cff[r, mem] / base[mem])
        bm[r] = lvl
    bm, nif = bm[r0:] / bm[r0], ny / ny[0]
    sb_, sn_ = curve_stats(bm, dates), curve_stats(nif, dates)
    print(
        f"\nBENCHMARKS  EW scored basket (monthly) CAGR {100 * sb_['cagr']:+.1f}% Sharpe {sb_['sharpe']:.2f} maxDD {100 * sb_['mdd']:.1f}% | NIFTY 500 price CAGR {100 * sn_['cagr']:+.1f}% Sharpe {sn_['sharpe']:.2f} maxDD {100 * sn_['mdd']:.1f}%"
    )

    full = trade_table(pct, prob, o)
    fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731
    z = NormalDist().inv_cdf(1 - 0.05 / 4 / 2)
    yrs = (dates[-1] - dates[0]).astype(float) / 365.25
    years = pd.DatetimeIndex(dates).year
    for n in (10, 20):
        sc.ORDER_VALUE = sc.Decimal(CAPITAL / n)
        costs._cache.clear()

        def slip(
            t_: np.ndarray,
        ) -> np.ndarray:  # one side's slippage fraction at the slot size (same formula as study_common.SlippageModel)
            return np.minimum(5 + 500 * float(sc.ORDER_VALUE) / np.maximum(t_, 1.0), 1000) / 1e4

        xo_ = np.minimum(full["xo"], T - 1)
        ub, ib = np.unique(full["eo"], return_inverse=True)
        us, is_ = np.unique(xo_, return_inverse=True)
        ec = np.array([costs.charges(pd.Timestamp(idx[a]).date(), "BUY") for a in ub])[ib] + slip(
            fl(o[full["eo"], full["j"]] * v[full["eo"], full["j"]])
        )
        xc = np.array([costs.charges(pd.Timestamp(idx[a]).date(), "SELL") for a in us])[is_] + slip(
            fl(o[xo_, full["j"]] * v[xo_, full["j"]])
        )

        def run(
            rank: np.ndarray, keep: np.ndarray, n: int = n, ec: np.ndarray = ec, xc: np.ndarray = xc
        ) -> dict:
            tr = {k: full[k][keep] for k in ("t", "j", "eo", "xo")} | {
                "rank": rank[keep],
                "ec": ec[keep],
                "xc": xc[keep],
            }
            res = simulate(o, cff, tr, n, r0, CAPITAL)
            eq = res["eq"][r0:] / CAPITAL
            st = curve_stats(eq, dates)
            st.update(
                eq=eq,
                trades=len(res["done"]),
                turnover=(res["bought"] + res["sold"]) / 2 / CAPITAL / yrs / float(np.nanmean(eq)),
                expo=float(np.nanmean(res["exposure"][r0:])),
            )
            return st

        top = full["pct"] >= THR
        st = run(full["pct"] + full["prob"] * 1e-3, top)
        rnd = [
            run(np.random.default_rng(k).random(len(top)), np.ones(len(top), bool))
            for k in range(draws)
        ]
        cg = np.array([s["cagr"] for s in rnd])
        m, lo, hi, nm = monthly_excess(st["eq"], bm, dates, z)
        ys, yb = year_returns(st["eq"], years), year_returns(bm, years)
        by_year = "  ".join(f"{y}: {100 * ys[y]:+.1f}% vs basket {100 * yb[y]:+.1f}%" for y in ys)
        a_ok, b_ok = st["cagr"] > np.percentile(cg, 95) and st["cagr"] > sb_["cagr"], lo > 0
        print(
            f"\nN={n:2d} RISE ODDS top 5%: CAGR {100 * st['cagr']:+.1f}%  Sharpe {st['sharpe']:.2f}  maxDD {100 * st['mdd']:.1f}%  turnover {st['turnover']:.0f}x/yr  trades {st['trades']}  exposure {100 * st['expo']:.0f}%\n"
            f"      calendar years {by_year}\n"
            f"      monthly excess vs EW basket {100 * m:+.2f}% [{100 * lo:+.2f},{100 * hi:+.2f}] n={nm}\n"
            f"      RANDOM x{draws}: CAGR p5 {100 * np.percentile(cg, 5):+.1f}%  median {100 * np.median(cg):+.1f}%  p95 {100 * np.percentile(cg, 95):+.1f}%  | Sharpe median {np.median([s['sharpe'] for s in rnd]):.2f}\n"
            f"      (a) CAGR above random p95 and basket: {'yes' if a_ok else 'NO'} | (b) excess CI above 0: {'yes' if b_ok else 'NO'} -> {'PASS (a lead)' if a_ok and b_ok else 'FAIL'}"
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=20)
    ap.add_argument(
        "--walkforward-from",
        type=int,
        help="make the scores inside this script, one model per year from this year (the product tables are not read or written)",
    )
    ap.add_argument(
        "--sim-from", help="start the simulation at this date (scores before it are dropped)"
    )
    ap.add_argument(
        "--scores-cache",
        help="with --walkforward-from: read the scores from this pickle if it exists, else make and save them",
    )
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.draws, a.walkforward_from, a.sim_from, a.scores_cache)
