# ruff: noqa: E501, E741
"""Strategies found on GitHub, tried on our engine (2026-11-21, owner request: "search github, find some good strategies and try them"). RESEARCH ONLY, development data only (Kite bars before the holdout start).
Only the written RULES of each repository were read (its README); none of its code was run. Their own results are not used: nothing here relies on a claim a repository makes.

Frozen before the first run. Same engine for every arm as study_trend_ride_exits.py: liquid stocks (20d turnover >= Rs 5 cr, 252 sessions of history), N slots (STUDY_SLOTS, 10 default), equal weight, DB cost at entry, next-open fills, flat start 2020-01-01.
  MINER   Minervini Trend Template (RyanJHamby/stock-screener): at least 7 of 8: close over SMA150 and SMA200; SMA150 over SMA200; SMA200 up over 21 sessions; SMA50 over SMA150 over SMA200; close over SMA50; 30% above the 252-session low close;
          within 25% of the 252-session high close; relative-strength line (close / equal-weight liquid index) higher than 63 sessions ago (the README gives no exact 'slope +0.15': this is my reading). Candidates strongest first by 126-session return. Exit: v2's patient exit.
  GOLD    50/200 golden cross (deshwalmahesh/NSE-Stock-Scanner): SMA50 crossed above SMA200 within the last 10 sessions and is above it; strongest first by 126-session return. Two exits: the patient exit (GOLD+PAT) and the cross itself, SMA50 under SMA200 (GOLD+DC).
  EDGE    Edge Swing style trend + RSI + volume (weanonymous01/Edge-Swing, simplified: its 0-100 score is not fully specified): close > SMA50 > SMA200, RSI14 between 45 and 65, volume above its 20-day mean; strongest first by 126-session return. Exit: patient exit.
  VOLMOM  Volatility-controlled momentum (uttamshloka/momentum-volatility-india): 189-session (9-month) return in the top decile AND 63-day volatility in the calmest 80%, both thresholds fixed per calendar year from PRIOR years only (all liquid stock-days);
          exit at the first of +4% target, -2% stop (both from the entry open; STOP FIRST when a bar touches both unless STUDY_TIE=win, the repository's own optimistic rule, run as a bracket; gaps fill at the open) or 10 sessions (close). Equal weight (the repository sizes by risk; not copied). Strongest first by 189-session return.
  BRK     the frozen breakout-only rule with the patient exit (breakout_ride v1), for reference.
CONTROLS (STUDY_DRAWS draws, default 60, random selection among liquid stocks and random order): RND+PAT, RND+TB (the +4/-2/10 barriers on random stocks), RND+DC (the cross exit on random stocks): what the EXIT alone gives with no edge in the entry.
Frozen read: an arm HAS AN EDGE if its Calmar is above the 95th percentile of the random draws with the SAME exit AND its net CAGR beats the index's; anything else is no evidence. One development period; the repositories chose their own rules after looking at data, so even a pass is a development lead, not proof.
usage: study_github_strategies.py [--db URL]"""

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


# ---------------- rule masks
SMA = {n: C.rolling(n).mean() for n in (20, 50, 150, 200)}
IDX = (1 + C.pct_change().where(liq).mean(axis=1).fillna(0)).cumprod()
RSLINE = C.div(IDX, axis=0)
lowc, highc = C.rolling(252).min(), C.rolling(252).max()
crit = [
    (C > SMA[150]) & (C > SMA[200]), SMA[150] > SMA[200], SMA[200] > SMA[200].shift(21), (SMA[50] > SMA[150]) & (SMA[150] > SMA[200]),
    C > SMA[50], C >= 1.30 * lowc, C >= 0.75 * highc, RSLINE > RSLINE.shift(63),
]  # fmt: skip
MINER = (sum(x.astype(int) for x in crit) >= 7).to_numpy()
cross = (SMA[50] > SMA[200]) & (SMA[50].shift(1) <= SMA[200].shift(1))
GOLD = ((SMA[50] > SMA[200]) & (cross.astype(int).rolling(10).max() > 0)).to_numpy()
DC = ((SMA[50] < SMA[200]) & SMA[200].notna()).to_numpy()
dd_ = C.diff()
gain, loss_ = (
    dd_.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(),
    (-dd_.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean(),
)
RSI14 = 100 - 100 / (1 + gain / loss_.replace(0, np.nan))
EDGE = (
    (C > SMA[50])
    & (SMA[50] > SMA[200])
    & (RSI14 >= 45)
    & (RSI14 <= 65)
    & (V > V.rolling(20).mean())
).to_numpy()
BRKM = (C > pc.rolling(20).max()).to_numpy()
R189 = C.pct_change(189)
VOL63 = C.pct_change().rolling(63).std()
YR = np.asarray(idx.year)
VOLMOM = np.zeros((T, S), bool)
for y in range(2020, 2025):
    prior = (YR < y)[:, None] & liq.to_numpy()
    thr_r = np.nanquantile(np.where(prior, R189.to_numpy(float), np.nan), 0.90)
    thr_v = np.nanquantile(np.where(prior, VOL63.to_numpy(float), np.nan), 0.80)
    rows_ = YR == y
    VOLMOM[rows_] = (R189.to_numpy(float)[rows_] >= thr_r) & (VOL63.to_numpy(float)[rows_] <= thr_v)
    print(
        f"{y}: prior-years thresholds: 189-session return >= {100 * thr_r:.0f}%, 63-day volatility <= {100 * thr_v:.2f}% a day"
    )
ELIG_ALL = (liq & ready).to_numpy()
HI, LO = H.to_numpy(float), L.to_numpy(float)
R126 = ORDERS["R0"]
ORD189 = -np.nan_to_num(R189.to_numpy(float), nan=-9.0)
COOLN = COOL.to_numpy(bool)
ARMS = {  # arm -> (entry mask, order, exit kind)
    "BRK+PAT": (ELIG_ALL & BRKM, R126, "PAT"), "MINER+PAT": (ELIG_ALL & MINER, R126, "PAT"), "GOLD+PAT": (ELIG_ALL & GOLD, R126, "PAT"), "GOLD+DC": (ELIG_ALL & GOLD, R126, "DC"),
    "EDGE+PAT": (ELIG_ALL & EDGE, R126, "PAT"), "VOLMOM+TB": (ELIG_ALL & VOLMOM, ORD189, "TB"),
    "RND+PAT": (ELIG_ALL, None, "PAT"), "RND+TB": (ELIG_ALL, None, "TB"), "RND+DC": (ELIG_ALL, None, "DC"),
}  # fmt: skip


TIE_WIN = (
    os.environ.get("STUDY_TIE") == "win"
)  # the repository's default: a bar that touches both the target and the stop counts as a WIN (optimistic bound); the default here is the stop first (pessimistic bound)


def portfolio(arm, seed, t0):
    sig0, order, kind = ARMS[arm]
    keys = np.random.default_rng(seed).random((T, S)) if order is None else None
    ret, buys, heldd = np.zeros(T), 0, 0
    held, sell, buy, block = set(), set(), [], np.zeros(S, int)
    ep, te = {}, {}
    for t in range(max(t0, 1), T):
        r = 0.0
        if kind == "TB":
            done = set()
            for s in list(held) + buy:
                new = s in buy
                e0 = o[t, s] if new else ep[s]
                prev = o[t, s] if new else c[t - 1, s]
                stop, tgt, op, lo, hi = 0.98 * e0, 1.04 * e0, o[t, s], LO[t, s], HI[t, s]
                fill = (
                    tgt
                    if TIE_WIN and lo <= stop < op < tgt <= hi
                    else op
                    if op <= stop
                    else stop
                    if lo <= stop
                    else op
                    if op >= tgt
                    else tgt
                    if hi >= tgt
                    else c[t, s]
                    if (not new and t - te[s] >= 10)
                    else None
                )
                if new:
                    ep[s], te[s] = o[t, s], t
                    r -= COST
                    buys += 1
                x = (fill if fill is not None else c[t, s]) / prev - 1
                r += x if np.isfinite(x) else 0.0
                if new:
                    held.add(s)
                if fill is not None:
                    done.add(s)
            held -= done
            buy = []
        else:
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
        if kind == "PAT":
            sell = {s for s in held if OUT[t, s]}
        elif kind == "DC":
            sell = {s for s in held if DC[t, s]}
        gate = sig0[t].copy()
        if kind == "PAT":
            gate &= ~COOLN[t]
        cand = np.flatnonzero(gate & (block <= t))
        cand = (
            cand[np.argsort(keys[t, cand], kind="stable")]
            if order is None
            else cand[np.argsort(order[t, cand], kind="stable")]
        )
        free = N - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret, buys, heldd


def work(a):
    return portfolio(*a)


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


T20 = int(np.argmax(YR >= 2020))
K = YR >= 2020
ic, idd, ik = stats(index_ret[K])
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
fixed_names = [a for a in ARMS if not a.startswith("RND")]
with mp.get_context("fork").Pool(3) as pool:
    fx = dict(
        zip(
            fixed_names,
            pool.map(work, [(a, 0, T20) for a in fixed_names], chunksize=1),
            strict=True,
        )
    )
    DRAWS = int(os.environ.get("STUDY_DRAWS", "60"))
    rnd = {
        a: pool.map(work, [(a, 900 + i, T20) for i in range(DRAWS)], chunksize=2)
        for a in ("RND+PAT", "RND+TB", "RND+DC")
    }
print(
    f"\n{'arm':<11}{'buys':>6}{'hold d':>8}{'invest%':>8}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}  net by year 2020-24"
)
M = {}
for a, (r, buys, hd) in fx.items():
    cg, dd, ca = stats(r[K])
    M[a] = (cg, ca)
    yrs = [np.prod(1 + r[YR == y]) - 1 for y in range(2020, 2025)]
    print(
        f"{a:<11}{buys:>6}{hd / max(buys, 1):>8.1f}{100 * hd / (N * K.sum()):>8.0f}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}  "
        + " ".join(f"{100 * y:+.0f}" for y in yrs)
    )
print("\nRANDOM selections with the same exit:")
q95 = {}
for a, runs in rnd.items():
    cal = np.array([stats(x[0][K])[2] for x in runs])
    cag = np.array([stats(x[0][K])[0] for x in runs])
    q95[a] = float(np.quantile(cal, 0.95))
    print(
        f"  {a:<8} Calmar median {np.median(cal):.2f} [5-95: {np.quantile(cal, 0.05):.2f}..{q95[a]:.2f}]  CAGR median {100 * np.median(cag):.1f}% [{100 * np.quantile(cag, 0.05):.1f}..{100 * np.quantile(cag, 0.95):.1f}]"
    )
print(
    "\n=== READ (frozen rule: Calmar above the 95th percentile of random selections with the same exit AND net CAGR above the index)"
)
for a in fixed_names:
    ctl = "RND+" + ARMS[a][2]
    ok = M[a][1] > q95[ctl] and M[a][0] > ic
    print(
        f"  {a:<11}{'HAS AN EDGE' if ok else 'no evidence':<14}[Calmar {M[a][1]:.2f} vs random 95th {q95[ctl]:.2f}; CAGR {100 * M[a][0]:.1f}% vs index {100 * ic:.1f}%]"
    )
