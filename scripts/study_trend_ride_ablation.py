# ruff: noqa: E501, E741
"""Trend ride v2 GATE ABLATION (2026-11-21, owner review "Experiment 1"). RESEARCH ONLY, development data only (Kite bars before the holdout start).

v2 buys a stock when ALL of: U uptrend (close above EMA50 and EMA50 up 0.5% in 10 sessions), H near high (close >= 90% of its 252-session high), M momentum (126-session return in the top 20% of liquid stocks), B fresh breakout
(close above the highest close of the previous 20 sessions); not in the 20-session cooldown; eligible (liquid, 252 sessions of history). The owner's "strong-stock gate" = U and H and M; "fresh breakout" = B.
Here all 16 on/off combinations of U, H, M, B are run, everything else identical (patient exit, cooldown, equal weight, DB cost, flat start 2020-01-01, candidates ordered by 126-session return as v2 does), at N slots (STUDY_SLOTS, 10 or 20).
Also: the four corners of the owner's table (gate yes/no x breakout yes/no) with RANDOM ORDER (STUDY_DRAWS draws each, default 100) to separate what the filter does from what the ordering does.
Marginal effect of each component = mean over the 8 settings of the other three of (metric with it on - metric with it off).
Frozen read: a component MATTERS if its mean change in Calmar is above +0.10 and positive in at least 6 of the 8 settings; the biggest mean change is called the main contributor. One development period; descriptive, not a new rule.
usage: study_trend_ride_ablation.py [--db URL]"""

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


import itertools  # noqa: E402

ELIG = (liq & ready & ~COOL).to_numpy()
RS = rs.to_numpy(float)
COMP = {
    "U": up.to_numpy(),
    "H": (C >= NEAR * C.rolling(252).max()).to_numpy(),
    "M": (rs >= 0.80).to_numpy(),
    "B": (C > pc.rolling(20).max()).to_numpy(),
}
ORDER0 = -np.nan_to_num(RS, nan=-1.0)


def sig_of(letters):
    m = ELIG.copy()
    for k in letters:
        m &= COMP[k]
    return m


SUBSETS = ["".join(x) for r in range(5) for x in itertools.combinations("UHMB", r)]
ARMS = {"S" + s: (sig_of(s), ORDER0) for s in SUBSETS}
CORNER = {"A gate+brk": "UHMB", "B gate only": "UHM", "C brk only": "B", "D neither": ""}
for s in CORNER.values():
    ARMS["R" + s] = (sig_of(s), None)
assert not (ARMS["SUHMB"][0] ^ (SIG & ELIG)).any()  # the full combination is exactly v2


def portfolio(arm, seed, t0):
    sig, order = ARMS[arm]
    rng = np.random.default_rng(seed)
    ret, inv, buys = np.zeros(T), np.zeros(T), 0
    held, sell, buy, block = set(), set(), [], np.zeros(S, int)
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
        ret[t], inv[t] = r / N, len(held) / N
        sell = {s for s in held if OUT[t, s]}
        cand = np.flatnonzero(sig[t] & (block <= t))
        cand = (
            cand[rng.permutation(len(cand))]
            if order is None
            else cand[np.argsort(order[t, cand], kind="stable")]
        )
        free = N - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret, inv, buys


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
ic, idd, ik = stats(index_ret[K])
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
with mp.get_context("fork").Pool(3) as pool:
    fixed = {}
    names = [a for a in ARMS if a.startswith("S")]
    for a, res in zip(
        names, pool.map(work, [(a, 0, T20) for a in names], chunksize=1), strict=True
    ):
        fixed[a] = res
    rnd = {}
    for nm, s in CORNER.items():
        rnd[nm] = pool.map(work, [("R" + s, 100 + i, T20) for i in range(DRAWS)], chunksize=4)
M = {}
print(
    f"\n{'on':<6}{'buys':>6}{'invest%':>8}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}  net by year 2020-24"
)
for s in SUBSETS:
    r, inv, buys = fixed["S" + s]
    cg, dd, ca = stats(r[K])
    M[s] = (cg, ca)
    yrs = [np.prod(1 + r[YR == y]) - 1 for y in range(2020, 2025)]
    print(
        f"{s or '-':<6}{buys:>6}{100 * inv[K].mean():>8.0f}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}  "
        + " ".join(f"{100 * y:+.0f}" for y in yrs)
    )
print(
    "\nOwner's 2x2 (breakout x strong gate): return order | random order (median of the draws, 5-95%) on Calmar and CAGR"
)
for nm, s in CORNER.items():
    cal = np.array([stats(x[0][K])[2] for x in rnd[nm]])
    cag = np.array([stats(x[0][K])[0] for x in rnd[nm]])
    print(
        f"  {nm:<13}[{s or '-':<4}] order: CAGR {100 * M[s][0]:5.1f}% Calmar {M[s][1]:5.2f} | random: CAGR {100 * np.median(cag):5.1f}% [{100 * np.quantile(cag, 0.05):.1f}..{100 * np.quantile(cag, 0.95):.1f}] Calmar {np.median(cal):4.2f} [{np.quantile(cal, 0.05):.2f}..{np.quantile(cal, 0.95):.2f}]"
    )
print(
    "\nMarginal effect of each component (mean over the 8 settings of the other three; with minus without):"
)
main = {}
for k in "UHMB":
    others = [x for x in "UHMB" if x != k]
    dc, dg = [], []
    for r in range(4):
        for combo in itertools.combinations(others, r):
            base_ = "".join(x for x in "UHMB" if x in combo)
            w = "".join(x for x in "UHMB" if x in base_ or x == k)
            dc.append(M[w][1] - M[base_][1])
            dg.append(M[w][0] - M[base_][0])
    main[k] = (float(np.mean(dc)), int(sum(x > 0 for x in dc)), float(np.mean(dg)))
    print(
        f"  {k}: mean change in Calmar {main[k][0]:+.2f} (positive in {main[k][1]} of 8), in net CAGR {100 * main[k][2]:+.1f} pts  -> {'MATTERS' if main[k][0] > 0.10 and main[k][1] >= 6 else 'does not clearly matter'}"
    )
print(f"main contributor: {max(main, key=lambda x: main[x][0])}")
