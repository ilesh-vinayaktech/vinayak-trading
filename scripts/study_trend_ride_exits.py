# ruff: noqa: E501, E741
"""Two simple exits on momentum and breakout entries: "sell when 2% below the high since entry" and "sell after two lower lows in a row" (2026-11-21, owner question). RESEARCH ONLY, development data only (Kite bars before the holdout start).

Entries (N slots, STUDY_SLOTS 10 or 20, equal weight, DB cost, flat start 2020-01-01, candidates strongest first, next-open fills, cooldown 20 sessions):
  BRK = the frozen breakout-only rule (breakout_ride v1): liquid, 252 sessions of history, close above the highest close of the previous 20 sessions; order by 126-session return.
  MOM = 12-1 momentum: the 20% best by close[t-21]/close[t-252]-1 among liquid stocks with a close above their 100-day average; order by that return (the frozen momentum candidate, bought daily).
Exits, decided at a close, sold at the next open:
  BASE = the strategy's current exit (BRK: 3 closes under EMA50 or the 4 ATR chandelier; MOM: close under the 100-day average).
  PCT2 = close <= 98% of the highest close since entry (the owner's 2%-from-the-high). PCT5 = 95%: context only, to tell a too-tight stop from a bad idea.
  LL2  = two lower lows in a row: low[t] < low[t-1] and low[t-1] < low[t-2].
Cooldown: BASE keeps its own (BRK: no entry while a patient-exit signal fired in the last 20 sessions; MOM: none). PCT and LL2 block a stock for 20 sessions after it is sold (LL2: after an LL2 signal).
CONTROL: the same four exits on RANDOM selections (any liquid stock, random order, same random keys for every exit so the comparison is paired), STUDY_DRAWS draws (default 60): the exit's effect on Calmar vs BASE across selections that have no edge of their own.
Frozen read: an exit HELPS an entry if its Calmar beats BASE's for that entry AND its CAGR is within 2 points of BASE or better AND, on the random selections, it beats BASE's Calmar in at least 75% of draws. Anything else is no evidence. One development period.
usage: study_trend_ride_exits.py [--db URL]"""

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


SMA100 = C.rolling(100).mean().to_numpy(float)
MOM = (C.shift(21) / C.shift(252) - 1).where(liq).to_numpy(float)
MOMRANK = pd.DataFrame(MOM, index=C.index, columns=C.columns).rank(axis=1, pct=True).to_numpy(float)
LOW = L.to_numpy(float)
LL2 = np.zeros((T, S), bool)
LL2[2:] = (LOW[2:] < LOW[1:-1]) & (LOW[1:-1] < LOW[:-2])
COOL_LL2 = pd.DataFrame(LL2).rolling(CD, min_periods=1).max().to_numpy(bool)
BRK_B = (C > pc.rolling(20).max()).to_numpy()
ELIG_ALL = (liq & ready).to_numpy()
ENTRY = {
    "BRK": (ELIG_ALL & BRK_B, ORDERS["R0"]),
    "MOM": (ELIG_ALL & (MOMRANK >= 0.80) & (c > SMA100), -np.nan_to_num(MOM, nan=-9.0)),
}
BASE_EXIT = {"BRK": OUT, "MOM": ~(c > SMA100) & np.isfinite(SMA100)}
RAND = ELIG_ALL  # random selections: any liquid stock; each exit brings its own cooldown


def portfolio(entry, exit_kind, seed, t0):
    """entry: 'BRK' | 'MOM' | 'RND'. exit_kind: 'BASE' | 'PCT2' | 'PCT5' | 'LL2'. Returns daily returns, buys, held stock-days."""
    if entry == "RND":
        sig0, order = RAND, None
        base_out = OUT
        keys = np.random.default_rng(seed).random((T, S))
        cool_base = COOL.to_numpy(bool)
    else:
        sig0, order = ENTRY[entry]
        base_out = BASE_EXIT[entry]
        keys = None
        cool_base = COOL.to_numpy(bool) if entry == "BRK" else None  # MOM's base has no cooldown
    pct = {"PCT2": 0.98, "PCT5": 0.95}.get(exit_kind)
    ret, buys, heldd = np.zeros(T), 0, 0
    held, sell, buy, block = set(), set(), [], np.zeros(S, int)
    peak = {}
    for t in range(max(t0, 1), T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        for s in sell:
            block[s] = t + CD if exit_kind != "BASE" else 0
            peak.pop(s, None)
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - COST
            held.add(s)
            peak[s] = c[t, s]
            buys += 1
        ret[t], heldd = r / N, heldd + len(held)
        for s in held:
            if np.isfinite(c[t, s]) and c[t, s] > peak.get(s, 0):
                peak[s] = c[t, s]
        if exit_kind == "BASE":
            sell = {s for s in held if base_out[t, s]}
        elif pct is not None:
            sell = {s for s in held if np.isfinite(c[t, s]) and c[t, s] <= pct * peak[s]}
        else:
            sell = {s for s in held if LL2[t, s]}
        gate = sig0[t].copy()
        if exit_kind == "BASE" and cool_base is not None:
            gate &= ~cool_base[t]
        if exit_kind == "LL2":
            gate &= ~COOL_LL2[t]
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


YR = np.asarray(idx.year)
T20 = int(np.argmax(YR >= 2020))
K = YR >= 2020
ic, idd, ik = stats(index_ret[K])
EXITS = ["BASE", "PCT2", "PCT5", "LL2"]
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
with mp.get_context("fork").Pool(3) as pool:
    fixed = {(e, x): None for e in ("BRK", "MOM") for x in EXITS}
    res = pool.map(work, [(e, x, 0, T20) for (e, x) in fixed], chunksize=1)
    fixed = dict(zip(fixed, res, strict=True))
    DRAWS = int(os.environ.get("STUDY_DRAWS", "60"))
    rnd = {
        x: pool.map(work, [("RND", x, 700 + i, T20) for i in range(DRAWS)], chunksize=2)
        for x in EXITS
    }
print(
    f"\n{'entry':<5}{'exit':<6}{'buys':>6}{'hold d':>8}{'invest%':>8}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}  net by year 2020-24"
)
M = {}
for (e, x), (r, buys, hd) in fixed.items():
    cg, dd, ca = stats(r[K])
    M[(e, x)] = (cg, ca)
    yrs = [np.prod(1 + r[YR == y]) - 1 for y in range(2020, 2025)]
    print(
        f"{e:<5}{x:<6}{buys:>6}{hd / max(buys, 1):>8.1f}{100 * hd / (N * K.sum()):>8.0f}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}  "
        + " ".join(f"{100 * y:+.0f}" for y in yrs)
    )
print(
    "\nRANDOM selections (paired draws): Calmar / CAGR median [5-95%] and share of draws where the exit beats BASE on Calmar"
)
base_cal = np.array([stats(q[0][K])[2] for q in rnd["BASE"]])
share = {}
for x in EXITS:
    cal = np.array([stats(q[0][K])[2] for q in rnd[x]])
    cag = np.array([stats(q[0][K])[0] for q in rnd[x]])
    share[x] = float(np.mean(cal > base_cal)) if x != "BASE" else float("nan")
    print(
        f"  {x:<6} Calmar {np.median(cal):5.2f} [{np.quantile(cal, 0.05):.2f}..{np.quantile(cal, 0.95):.2f}]  CAGR {100 * np.median(cag):5.1f}% [{100 * np.quantile(cag, 0.05):.1f}..{100 * np.quantile(cag, 0.95):.1f}]"
        + ("" if x == "BASE" else f"   beats BASE in {100 * share[x]:.0f}% of draws")
    )
print("\n=== READ (frozen rule)")
for e in ("BRK", "MOM"):
    for x in ("PCT2", "LL2"):
        ok = (
            M[(e, x)][1] > M[(e, "BASE")][1]
            and M[(e, x)][0] >= M[(e, "BASE")][0] - 0.02
            and share[x] >= 0.75
        )
        print(
            f"  {e} {x}: {'HELPS' if ok else 'no evidence'}  [Calmar {M[(e, x)][1]:.2f} vs BASE {M[(e, 'BASE')][1]:.2f}; CAGR {100 * M[(e, x)][0]:.1f}% vs {100 * M[(e, 'BASE')][0]:.1f}%; beats BASE on {100 * share[x]:.0f}% of random-selection draws]"
        )
