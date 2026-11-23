# ruff: noqa: E501, E741
"""12-1 momentum: monthly vs WEEKLY vs daily rebalance, two exits (2026-11-21, owner: "momentum 12-1 works, can't we run the same on weekly?"). RESEARCH ONLY, development data only (before the holdout).

Rule (the frozen momentum candidate and MOMENTUM_12M_M, one rule family): score = close[t-21] / close[t-252] - 1 over liquid stocks (turnover >= Rs 5 cr, 252 sessions of history); a stock may be BOUGHT only on a REBALANCE day, only if its score is in the top 20% AND its close is above its 100-day average; strongest first into free slots
(N slots, STUDY_SLOTS default 15 = MOMENTUM_12M_M's 15; equal weight; next-open fills; DB cost at entry; flat start 2020-01-01). Rebalance day: M = last session of the month, W = last session of the week, D = every session.
Exits: DMA = close under the 100-day average, checked EVERY day (the frozen candidate); RANK = on a rebalance day, score falls below the median (MOMENTUM_12M_M's 'weakest half'); no daily check.
CONTROL: random selection among the stocks that pass the same filters, same frequency and exit (STUDY_DRAWS draws, default 30). Frozen read: an arm HAS AN EDGE if its Calmar is above the 95th percentile of its random draws AND its net CAGR beats the equal-weight liquid index; otherwise no evidence. Reported too: buys, turnover, hold, cost drag.
usage: study_momentum_frequency.py [--db URL]"""

import argparse
import json
import multiprocessing as mp
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from study_common import BARS, Costs, describe, flat_cost  # noqa: E402,I001

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
LOCK = json.loads(
    (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
)
END = LOCK["holdout_start"]  # the holdout is never read
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
    sc = conn.execute(
        "SELECT day, instrument_id, score::float8 FROM stock_score_history WHERE day < %s", (END,)
    ).fetchall()
    ro = conn.execute(
        "SELECT day, instrument_id, pct::float8 FROM rise_odds WHERE kind = 'rel' AND horizon = 5 AND day < %s",
        (END,),
    ).fetchall()
    print(describe(Costs(conn)))
d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
O, H, L, C, V = (
    d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
)
T, S = C.shape
idx = pd.DatetimeIndex(C.index)
N, CD, NEAR = int(os.environ.get("STUDY_SLOTS", "10")), 20, 0.90
DRAWS = int(os.environ.get("STUDY_DRAWS", "100"))
liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
ready = C.notna().cumsum() >= 252
ema50 = C.ewm(span=50, adjust=False).mean()
pc = C.shift(1)
tr = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
top = H.rolling(22).max()
up = (C > ema50) & (ema50 > ema50.shift(10) * 1.005)
rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
strong = up & (C >= NEAR * C.rolling(252).max()) & (rs >= 0.80)
index_ret = C.pct_change().where(liq).mean(axis=1).fillna(0).to_numpy()
o, c = O.to_numpy(float), C.to_numpy(float)
PATIENT_DF = ((C < ema50).rolling(3).sum() == 3) | (C <= top - 4 * atr)
COOL = PATIENT_DF.rolling(CD, min_periods=1).max().astype(bool)
SIG = (((C > pc.rolling(20).max()) & up) & (liq & ready) & (strong & ~COOL)).to_numpy()
OUT = PATIENT_DF.to_numpy()
ORDER = -np.nan_to_num(rs.to_numpy(float), nan=-1.0)
COST = flat_cost()


def book(rows, tol):
    """days x stocks matrix of a score, aligned to the panel: the latest row on or before each session (within `tol` days; row-level, so a stock missing from that row has no figure)."""
    df = pd.DataFrame(rows, columns=["d", "iid", "v"])
    df["d"] = pd.to_datetime(df["d"])
    wide = df.pivot(index="d", columns="iid", values="v").sort_index()
    return (
        wide.reindex(idx, method="ffill", tolerance=pd.Timedelta(days=tol))
        .reindex(columns=C.columns)
        .to_numpy(float)
    )


SWING, RISE = book(sc, 10), book(ro, 0)
RS = rs.to_numpy(float)
ORDERS = {
    "R0": -np.nan_to_num(RS, nan=-1.0),
    "R1": -np.nan_to_num(SWING, nan=-1.0),
    "R2": -np.nan_to_num(RISE, nan=-1.0),
}  # ascending sort: the highest score first, no figure last


N = int(os.environ.get("STUDY_SLOTS", "15"))
SMA100 = C.rolling(100).mean().to_numpy(float)
MOM = (C.shift(21) / C.shift(252) - 1).where(liq & ready)
RANKP = MOM.rank(axis=1, pct=True).to_numpy(float)
ELIG = (liq & ready).to_numpy() & np.isfinite(SMA100)
ABOVE = c > SMA100
ORDER = -np.nan_to_num(MOM.to_numpy(float), nan=-9.0)
dts = pd.DatetimeIndex(idx)
last_m = np.append(dts.month[1:] != dts.month[:-1], True)
last_w = np.append(
    dts.isocalendar().week.to_numpy()[1:] != dts.isocalendar().week.to_numpy()[:-1], True
)
REB = {"M": last_m, "W": last_w, "D": np.ones(T, bool)}
SIGM = ELIG & ABOVE & (RANKP >= 0.80)


def portfolio(freq, exit_kind, rand, seed, t0):
    reb = REB[freq]
    keys = np.random.default_rng(seed).random((T, S)) if rand else None
    base = ELIG & ABOVE if rand else SIGM
    ret, buys, heldd = np.zeros(T), 0, 0
    held, sell, buy = set(), set(), []
    for t in range(max(t0, 1), T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - COST
            held.add(s)
            buys += 1
        ret[t], heldd = r / N, heldd + len(held)
        if exit_kind == "DMA":
            sell = {s for s in held if not (c[t, s] > SMA100[t, s])}
        else:
            sell = {s for s in held if reb[t] and not (RANKP[t, s] >= 0.5)} if reb[t] else set()
        buy = []
        if reb[t]:
            cand = np.flatnonzero(base[t])
            cand = (
                cand[np.argsort(keys[t, cand], kind="stable")]
                if rand
                else cand[np.argsort(ORDER[t, cand], kind="stable")]
            )
            free = N - (len(held) - len(sell))
            buy = [
                int(s)
                for s in cand
                if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
            ][: max(free, 0)]
    return ret, buys, heldd


def work(a):
    return portfolio(*a)


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


YR = np.asarray(idx.year)
T20 = int(np.argmax(YR >= 2020))
K = YR >= 2020
ic_, idd, ik = stats(index_ret[K])
ARMS = [(f, x) for x in ("DMA", "RANK") for f in ("M", "W", "D")]
DRAWS = int(os.environ.get("STUDY_DRAWS", "30"))
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index CAGR {100 * ic_:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
with mp.get_context("fork").Pool(3) as pool:
    fx = dict(
        zip(
            ARMS, pool.map(work, [(f, x, False, 0, T20) for f, x in ARMS], chunksize=1), strict=True
        )
    )
    rnd = {
        a: pool.map(work, [(a[0], a[1], True, 600 + i, T20) for i in range(DRAWS)], chunksize=2)
        for a in ARMS
    }
print(
    f"\n{'rebalance':<10}{'exit':<6}{'buys':>6}{'hold d':>8}{'cost/yr':>9}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}  net by year 2020-24                random Calmar median [5-95]   HAS EDGE?"
)
for a in ARMS:
    r, buys, hd = fx[a]
    cg, dd, ca = stats(r[K])
    yrs = [np.prod(1 + r[YR == y]) - 1 for y in range(2020, 2025)]
    cal = np.array([stats(x[0][K])[2] for x in rnd[a]])
    q95 = float(np.quantile(cal, 0.95))
    ok = ca > q95 and cg > ic_
    drag = buys * COST / N / (K.sum() / 252)
    print(
        f"{a[0]:<10}{a[1]:<6}{buys:>6}{hd / max(buys, 1):>8.0f}{100 * drag:>8.1f}%{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}  "
        + " ".join(f"{100 * y:+4.0f}" for y in yrs)
        + f"      {np.median(cal):.2f} [{np.quantile(cal, 0.05):.2f}..{q95:.2f}]   {'YES' if ok else 'no'}"
    )
