# ruff: noqa: E501, E741
"""POWER CHECK of our own test (2026-11-21, owner: "50 strategies and not even 5 pass: are we doing something wrong?"). RESEARCH ONLY, development data only.

Question: can the pass rule we use (Calmar above the 95th percentile of random stocks with the same exit AND net CAGR above the equal-weight index) DETECT a real edge of a realistic size? A POSITIVE CONTROL: an oracle that picks stocks with a
controlled amount of knowledge of their next 21 sessions (look-ahead ON PURPOSE, for calibration only; it is not a strategy). Score = rho x normal-score(rank of the stock's next-21-session return) + sqrt(1-rho^2) x normal noise (a first version used uniform noise, which is bounded and made the oracle far too sharp: rho = 0.02 gave +41 points of CAGR; discarded), so rho is the daily rank information
coefficient (IC) of the selection. rho = 0 is pure luck (the random-selection control). Everything else is the frozen breakout engine's: liquid stocks, v2's patient exit and cooldown, 10 slots (STUDY_SLOTS), equal weight, DB cost, next-open fills, flat start 2020-01-01.
Reported per rho: median net CAGR and Calmar, and the SHARE OF RUNS that pass the frozen rule (the 95th percentile of the rho = 0 runs, STUDY_DRAWS of them, default 80, and the index's CAGR). A test that passes almost none of the runs at rho = 0.05 cannot see an edge of that size.
For scale: the rank ICs measured in our own studies were about 0.03 (12-1 momentum) to 0.04 (the learned entry model); a rho above 0.10 is a very strong signal in practice.
usage: study_power_check.py [--db URL]"""

import argparse
import json
import multiprocessing as mp
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from scipy.special import ndtri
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


ELIG = (liq & ready).to_numpy()
COOLN = COOL.to_numpy(bool)
FWD = (C.shift(-21) / C - 1).where(liq & ready)
RANK = FWD.rank(axis=1, pct=True).to_numpy(float)
Z = np.nan_to_num(
    ndtri(np.clip(RANK, 0.0005, 0.9995)), nan=0.0
)  # normal scores of the rank: with a normal noise term below, rho is the true correlation


def portfolio(rho, seed, t0):
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal((T, S))
    score = rho * Z + np.sqrt(1 - rho * rho) * noise
    ret, buys = np.zeros(T), 0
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
        ret[t] = r / N
        sell = {s for s in held if OUT[t, s]}
        cand = np.flatnonzero(ELIG[t] & ~COOLN[t])
        cand = cand[np.argsort(-score[t, cand], kind="stable")]
        free = N - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret, buys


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
DRAWS = int(os.environ.get("STUDY_DRAWS", "80"))
RHOS = [0.0, 0.02, 0.05, 0.10, 0.20]
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index CAGR {100 * ic_:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
with mp.get_context("fork").Pool(3) as pool:
    runs = {
        rho: pool.map(
            work,
            [
                (rho, 40 + i + int(rho * 1000) * 1000, T20)
                for i in range(DRAWS if rho == 0 else DRAWS // 3)
            ],
            chunksize=2,
        )
        for rho in RHOS
    }
base = np.array([stats(x[0][K])[2] for x in runs[0.0]])
q95, q90, q50 = (float(np.quantile(base, p)) for p in (0.95, 0.90, 0.50))
base_cagr = np.array([stats(x[0][K])[0] for x in runs[0.0]])
print(
    f"\nrho = 0 (pure luck, {len(base)} runs): Calmar median {q50:.2f}, 90th pct {q90:.2f}, 95th pct {q95:.2f}; CAGR median {100 * np.median(base_cagr):.1f}% [5-95: {100 * np.quantile(base_cagr, 0.05):.1f}..{100 * np.quantile(base_cagr, 0.95):.1f}]"
)
print(
    f"\n{'rho (IC)':<10}{'runs':>5}{'median CAGR':>13}{'median DD':>11}{'median Calmar':>14}{'pass frozen rule':>18}{'pass if only Calmar>95th':>26}{'pass if Calmar>90th and CAGR>index':>36}"
)
for rho, rr in runs.items():
    st = np.array([stats(x[0][K]) for x in rr])
    a = np.mean((st[:, 2] > q95) & (st[:, 0] > ic_))
    b = np.mean(st[:, 2] > q95)
    c_ = np.mean((st[:, 2] > q90) & (st[:, 0] > ic_))
    print(
        f"{rho:<10}{len(rr):>5}{100 * np.median(st[:, 0]):>12.1f}%{100 * np.median(st[:, 1]):>10.1f}%{np.median(st[:, 2]):>14.2f}{100 * a:>17.0f}%{100 * b:>25.0f}%{100 * c_:>35.0f}%"
    )
