# ruff: noqa: E501
"""Pooled weak signals (2026-11-22): do four weak, different signals add up to one usable score? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Idea (how funds work): many weak signals, pooled with NO fitting, beat any one of them (IR ~ IC * sqrt(breadth)).
DEV DATA ONLY: bars before 2025-01-01 (config/research_holdout.json); the 2025-26 holdout is NOT read. A holdout read needs ONE frozen configuration from this output and the owner's explicit approval.
Signals (all causal at the close of day t; higher = better; liquid = 20d turnover >= Rs 5 cr):
  MOM12-1  close[t-21]/close[t-252]-1          DELIV60  mean(delivery_qty/volume) over 60 sessions (>= 40 seen)
  REV5     -(close/close[t-5]-1)               HI252    close / 252-day high
Pools = equal-weight mean of each signal's cross-sectional percentile rank among liquid stocks (all components must exist): POOL4 = all four | POOL_MD = MOM12-1 + DELIV60.
POOL_MD is a REFERENCE ONLY: the momentum x delivery composite already spent its one holdout read on 2026-11-21 and FAILED (agent-suggestions-test-2026-11-21); its holdout must not be read again. HI252 (52-week high) already failed on dev.
Part 1: monthly cross-sectional rank IC of each signal and pool vs the next month's close-to-close return (mean, t, positive months, by year, pairwise signal rank correlation).
Part 2: the baselines engine (study_baselines.main: top-10 monthly, Rs 10 lakh, DB costs + slippage, next-open fills, random draws, monthly-rebalanced EW basket) run with these scores in place of its own.
Pass reading (no new rule): a pool is interesting only if its CAGR/Sharpe beats MOM12-1 alone AND sits outside the RANDOM p5..p95 band AND its monthly excess CI vs the basket is above 0.
GRID (--grid, added 2026-11-22 BEFORE its first run, after the first result): rebalance offset 0/5/10/15 sessions after month-end x slots 10/15/20/25 = 16 cells, 5 random draws each, dev only.
Grid reading (frozen): POOL4 is robust only if, over the 16 cells, (a) its Sharpe beats MOM12-1's in >= 12, (b) its maxDD is shallower than MOM12-1's in >= 12, (c) its offset-averaged CAGR is above the basket's in every slot count, (d) its CAGR sits above the random median in every cell. Otherwise the first result was an offset/slot accident.
POOL3 (added 2026-11-22 BEFORE its first run, after the grid result): MOM12-1 + HI252 + REV5, NO delivery, to separate the pool from the delivery idea that failed its holdout. Same 16 cells, same reading as POOL4 (a)-(d) with POOL3 in place of POOL4; it also must not lose to POOL4 by more than 0.15 Sharpe on the offset-average at any slot count, else the drawdown cut was the delivery signal.
usage: study_pooled_signals.py [--db URL] [--draws N] [--grid] | --selftest"""

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_baselines as sb
from study_trend_cross_deep import END

NAMES = ("MOM12-1", "DELIV60", "REV5", "HI252")


def raw_signals(C: pd.DataFrame, D: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The four signals (rows = dates, cols = stocks). D = delivery fraction, same shape as C."""
    return {
        "MOM12-1": C.shift(21) / C.shift(252) - 1,
        "DELIV60": D.rolling(60, min_periods=40).mean(),
        "REV5": -(C / C.shift(5) - 1),
        "HI252": C / C.rolling(252, min_periods=200).max(),
    }


def pool(
    sig: dict[str, pd.DataFrame], liquid: pd.DataFrame, names: tuple[str, ...]
) -> pd.DataFrame:
    """Equal-weight mean of cross-sectional percentile ranks among liquid stocks; NaN unless every component exists."""
    ranks = [sig[n].where(liquid).rank(axis=1, pct=True) for n in names]
    return sum(ranks[1:], ranks[0]) / len(ranks)


def rank_ic(score: np.ndarray, fwd: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """Spearman IC per rebalance row between the score and the forward return."""
    out = []
    for t in rows:
        ok = np.isfinite(score[t]) & np.isfinite(fwd[t])
        if ok.sum() < 30:
            continue
        a = pd.Series(score[t, ok]).rank().to_numpy()
        b = pd.Series(fwd[t, ok]).rank().to_numpy()
        out.append(np.corrcoef(a, b)[0, 1])
    return np.array(out)


def selftest() -> None:
    rng = np.random.default_rng(3)
    T, S = 400, 40
    C = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (T, S)), axis=0)))
    D = pd.DataFrame(rng.uniform(0.2, 0.8, (T, S)))
    liq = pd.DataFrame(np.ones((T, S), bool))
    full = raw_signals(C, D)
    for n in NAMES:  # no look-ahead: a truncated panel gives the same value on its last row
        for t in (300, 399):
            a = raw_signals(C.iloc[: t + 1], D.iloc[: t + 1])[n].iloc[t].to_numpy()
            assert np.allclose(a, full[n].iloc[t].to_numpy(), equal_nan=True), n
    p = pool(full, liq, NAMES)
    ok = p.iloc[399].dropna()
    assert 0 < ok.min() and ok.max() <= 1, "pool is a mean of percentile ranks"
    liq2 = liq.copy()
    liq2[0] = False
    assert np.isnan(pool(full, liq2, NAMES).iloc[399, 0]), "an illiquid stock has no pooled score"
    fwd = np.roll(C.to_numpy(), -21, axis=0) / C.to_numpy() - 1
    assert np.allclose(rank_ic(fwd, fwd, np.arange(50, 300, 21)), 1.0), (
        "a score equal to the outcome has IC 1"
    )
    assert abs(rank_ic(rng.random((T, S)), fwd, np.arange(50, 300, 5)).mean()) < 0.1, (
        "noise has IC ~0"
    )
    print(
        "selftest ok: signals causal, pool = mean of liquid percentile ranks, IC 1 for a perfect score, ~0 for noise"
    )


def grid(db: str, draws: int) -> None:
    """Re-run the engine for every (offset, slots): the rebalance rows are month-end + offset sessions, slots = N."""
    import contextlib
    import io
    import re

    orig = sb.month_end_rows
    pat = re.compile(
        r"^\s+(\S+)\s+CAGR\s+([+-][\d.]+)%\s+Sharpe\s+(-?[\d.]+)\s+maxDD\s+(-?[\d.]+)%"
    )
    out: dict[tuple[int, int], dict[str, tuple[float, float, float]]] = {}
    base: dict[tuple[int, int], tuple[float, float]] = {}
    for off in (0, 5, 10, 15):
        for n in (10, 15, 20, 25):
            sb.N_SLOTS = n
            sb.month_end_rows = lambda idx, r0, o=off: (
                orig(idx, r0)[orig(idx, r0) + o < len(idx) - 2] + o
            )  # type: ignore[assignment]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                main(db, draws, part1=False)
            res, rnd = {}, (0.0, 0.0)
            for ln in buf.getvalue().splitlines():
                if m := pat.match(ln):
                    res[m[1]] = (float(m[2]), float(m[3]), float(m[4]))
                if "RANDOM" in ln and (m := re.search(r"median ([+-][\d.]+)%", ln)):
                    rnd = (float(m[1]), 0.0)
                if "MONTHLY rebalanced (fair)" in ln and (
                    m := re.search(r"CAGR\s+([+-][\d.]+)%\s+Sharpe\s+([\d.]+)", ln)
                ):
                    base[(off, n)] = (float(m[1]), float(m[2]))
            out[(off, n)] = {k: res[k] for k in ("MOM12-1", "POOL4", "POOL_MD", "POOL3")} | {
                "RND": (rnd[0], 0.0, 0.0)
            }
            print(
                f"off {off:2d} N {n:2d}  "
                + "  ".join(
                    f"{k} {v[0]:+6.1f}% S{v[1]:.2f} DD{v[2]:6.1f}%"
                    for k, v in out[(off, n)].items()
                    if k != "RND"
                )
                + f"  | random median {rnd[0]:+.1f}%  basket {base[(off, n)][0]:+.1f}%",
                flush=True,
            )
    cells = list(out)
    sh = sum(out[c]["POOL4"][1] > out[c]["MOM12-1"][1] for c in cells)
    dd = sum(
        out[c]["POOL4"][2] > out[c]["MOM12-1"][2] for c in cells
    )  # maxDD is negative: larger = shallower
    rn = sum(out[c]["POOL4"][0] > out[c]["RND"][0] for c in cells)
    print(
        f"\n(a) POOL4 Sharpe > MOM12-1 in {sh}/16 | (b) POOL4 maxDD shallower in {dd}/16 | (d) POOL4 CAGR > random median in {rn}/16"
    )
    sh3 = sum(out[c]["POOL3"][1] > out[c]["MOM12-1"][1] for c in cells)
    dd3 = sum(out[c]["POOL3"][2] > out[c]["MOM12-1"][2] for c in cells)
    rn3 = sum(out[c]["POOL3"][0] > out[c]["RND"][0] for c in cells)
    print(
        f"(a) POOL3 Sharpe > MOM12-1 in {sh3}/16 | (b) POOL3 maxDD shallower in {dd3}/16 | (d) POOL3 CAGR > random median in {rn3}/16"
    )
    for n in (10, 15, 20, 25):
        a3 = [
            float(np.mean([out[(o, n)][k][i] for o in (0, 5, 10, 15)]))
            for k in ("POOL3", "POOL4")
            for i in (0, 1, 2)
        ]
        print(
            f"N {n}: POOL3 CAGR {a3[0]:+.1f}% Sharpe {a3[1]:.2f} maxDD {a3[2]:.1f}% | POOL4 CAGR {a3[3]:+.1f}% Sharpe {a3[4]:.2f} maxDD {a3[5]:.1f}% | POOL3 worst cell CAGR {min(out[(o, n)]['POOL3'][0] for o in (0, 5, 10, 15)):+.1f}%"
        )
    for n in (10, 15, 20, 25):
        av = lambda k, i, n=n: float(np.mean([out[(o, n)][k][i] for o in (0, 5, 10, 15)]))  # noqa: E731
        print(
            f"N {n}: offset-averaged CAGR  POOL4 {av('POOL4', 0):+.1f}%  MOM12-1 {av('MOM12-1', 0):+.1f}%  POOL_MD {av('POOL_MD', 0):+.1f}%  basket {np.mean([base[(o, n)][0] for o in (0, 5, 10, 15)]):+.1f}% | Sharpe POOL4 {av('POOL4', 1):.2f} MOM12-1 {av('MOM12-1', 1):.2f} | maxDD POOL4 {av('POOL4', 2):.1f}% MOM12-1 {av('MOM12-1', 2):.1f}% | worst-cell CAGR POOL4 {min(out[(o, n)]['POOL4'][0] for o in (0, 5, 10, 15)):+.1f}%"
        )


def main(db: str, draws: int, part1: bool = True) -> None:
    import psycopg
    from study_common import BARS

    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, close::float8, volume::float8, delivery_qty::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (END,),
        ).fetchall()
    d = pd.DataFrame(rows, columns=["iid", "d", "c", "v", "dq"])
    d["d"] = pd.to_datetime(d["d"])
    d["dp"] = d["dq"] / d["v"].where(d["v"] > 0)
    P = {k: d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("c", "v", "dp")}
    Cp, Vp, Dp = P["c"], P["v"], P["dp"].clip(0, 1)
    liquid = ((Cp * Vp).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
    sig = raw_signals(Cp, Dp)
    allsc = {n: sig[n].where(liquid) for n in NAMES}
    allsc["POOL4"] = pool(sig, liquid, NAMES)
    allsc["POOL_MD"] = pool(sig, liquid, ("MOM12-1", "DELIV60"))
    allsc["POOL3"] = pool(sig, liquid, ("MOM12-1", "HI252", "REV5"))

    idx = Cp.index.values.astype("datetime64[D]")
    r0 = int(np.searchsorted(idx, np.datetime64(sb.FIRST)))
    rebal = sb.month_end_rows(idx, r0)
    cf = Cp.ffill().to_numpy(float)
    fwd = np.full(cf.shape, np.nan)
    for a, b in zip(rebal[:-1], rebal[1:], strict=True):
        fwd[a] = cf[b] / cf[a] - 1
    print(
        f"PART 1: monthly rank IC vs next-month close-to-close return, {len(rebal) - 1} months from {idx[r0]} to {idx[-1]} (dev only)"
    )
    for n, s in allsc.items() if part1 else ():
        ic = rank_ic(s.to_numpy(float), fwd, rebal[:-1])
        yrs = (
            pd.Series(ic, index=pd.DatetimeIndex(idx[rebal[:-1]][: len(ic)]).year)
            .groupby(level=0)
            .mean()
        )
        print(
            f"  {n:8s} mean IC {ic.mean():+.4f}  t {ic.mean() / ic.std(ddof=1) * np.sqrt(len(ic)):+5.2f}  positive months {100 * (ic > 0).mean():4.0f}%  by year {' '.join(f'{v:+.3f}' for v in yrs.to_numpy())}"
        )
    if part1:
        cor = np.nanmean(
            [
                pd.DataFrame({n: sig[n].where(liquid).iloc[t] for n in NAMES})
                .corr(method="spearman")
                .to_numpy()
                for t in rebal[:-1:3]
            ],
            axis=0,
        )
        print(
            "  mean pairwise rank correlation of signals (low = pooling helps):\n"
            + pd.DataFrame(cor, index=NAMES, columns=NAMES).round(2).to_string()
        )

    print("\nPART 2: baselines engine, top-10 monthly with these scores")
    sb.scores = lambda C: {
        n: s.reindex(index=C.index, columns=C.columns).to_numpy(float) for n, s in allsc.items()
    }  # type: ignore[assignment]
    sb.main(db, draws)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=20)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--grid", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    elif a.grid:
        grid(a.db, a.draws)
    else:
        main(a.db, a.draws)
