# ruff: noqa: E501, E741
"""MACD cross as an EARLY EXIT on Trend ride and Breakout ride entries (2026-11-22, owner question: "sell at the MACD 12 26 9 cross, we can easily sell early"). RESEARCH ONLY, development data only (Kite bars before the holdout start). FROZEN BEFORE THE FIRST RUN.

Entries (N slots, STUDY_SLOTS 10 or 20, equal weight, flat DB cost, next-open fills, candidates strongest first by 126-session return, entry not while cooling):
  TR2 = trend ride v2: liquid, 252 sessions of history, UP (close over EMA50 and EMA50 0.5% above its value 10 sessions ago), within 10% of the 252-session high, 126-session return in the top 20%, and a close above the highest close of the previous 20 sessions.
  BRK = breakout ride v1: liquid, 252 sessions of history, close above the highest close of the previous 20 sessions (no strength test).
Exits, decided at a close, sold at the next open:
  BASE = the strategies' own patient exit: 3 closes under EMA50, or a close at or under the chandelier (22-session high minus 4 x ATR14).
  MXA  = the MACD(12,26,9) line crosses BELOW its signal line (the owner's idea, as the only exit).
  MXB  = BASE or MXA, whichever comes first (the owner's idea as an early-exit overlay).
  MXC  = BASE or the MACD histogram below zero on 3 closes in a row (the same idea with the confirmation BASE itself uses).
Cooldown: after a BASE-type patient signal 20 sessions (the rule's own); after a sale by any other exit the stock is blocked for 20 sessions.
Phases: the simulation starts flat at 2020-01-01 plus 0, 5, 10 and 15 sessions (a single start date moved a concentrated slot portfolio from +28% to +60% CAGR in an earlier study): every number is the MEDIAN over the 4 phases.
CONTROL: the same four exits on RANDOM selections (any liquid stock, random order, the same keys for every exit so the comparison is paired), STUDY_DRAWS draws (default 60).
Frozen read: an exit HELPS an entry if, over the phases, its median Calmar beats BASE's AND its median CAGR is within 2 points of BASE or better AND it beats BASE's Calmar in at least 3 of the 4 phases AND, on the random selections, it beats BASE's Calmar in at least 75% of draws. Anything else is no evidence.
Costs: the DB schedule's round trip at Rs 20,000 (about 0.40%) per trade; idle slots earn 0.
usage: study_macd_exit.py [--db URL] | --selftest"""

import argparse
import json
import multiprocessing as mp
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
ap.add_argument("--selftest", action="store_true")
a = ap.parse_args()


def macd_signals(C: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(cross, hist3): cross = the MACD line crossed below its signal line on this close; hist3 = the MACD histogram was below zero on this and the 2 previous closes. Both use only closes up to the day."""
    macd = C.ewm(span=12, adjust=False).mean() - C.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    hist = macd - sig
    return (hist < 0) & (hist.shift(1) >= 0), (hist < 0).rolling(3).sum() == 3


if a.selftest:
    close = pd.DataFrame({0: 100 + 30 * np.sin(np.arange(300) / 25.0)})
    cross, h3 = macd_signals(close)
    days = np.flatnonzero(cross[0].to_numpy())
    assert len(days) >= 2, "a swinging series crosses down more than once"
    first = int(days[0])
    assert bool(macd_signals(close.iloc[: first + 1])[0][0].iloc[-1]) and not bool(
        macd_signals(close.iloc[:first])[0][0].iloc[-1]
    ), "no look-ahead: the truncated series gives the same value"
    assert bool(h3[0].iloc[first + 2]) or not bool(cross[0].iloc[first + 1 : first + 3].any()), (
        "three closes under zero after the cross confirm it"
    )
    print(
        "selftest ok: the cross fires only on the day the histogram turns negative, no look-ahead, 3-close confirmation"
    )
    sys.exit(0)
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")

import psycopg  # noqa: E402
from study_common import BARS, Costs, describe, flat_cost  # noqa: E402,I001

LOCK = json.loads(
    (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
)
END = LOCK["holdout_start"]  # the holdout is never read
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
    print(describe(Costs(conn)))
d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
O, H, L, C, V = (
    d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
)
T, S = C.shape
idx = pd.DatetimeIndex(C.index)
N, CD, NEAR = int(os.environ.get("STUDY_SLOTS", "10")), 20, 0.90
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
PATIENT = ((C < ema50).rolling(3).sum() == 3) | (C <= top - 4 * atr)
COOL = PATIENT.rolling(CD, min_periods=1).max().astype(bool).to_numpy(bool)
CROSS_DF, H3_DF = macd_signals(C)
CROSS, H3 = CROSS_DF.to_numpy(bool), H3_DF.to_numpy(bool)
OUT = PATIENT.to_numpy(bool)
EXIT = {"BASE": OUT, "MXA": CROSS, "MXB": OUT | CROSS, "MXC": OUT | H3}
ORDER = -np.nan_to_num(rs.to_numpy(float), nan=-1.0)
ELIG = (liq & ready).to_numpy(bool)
BRK_B = (C > pc.rolling(20).max()).to_numpy(bool)
ENTRY = {"TR2": ELIG & BRK_B & up.to_numpy(bool) & strong.to_numpy(bool), "BRK": ELIG & BRK_B}
COST = flat_cost()


def portfolio(entry: str, exit_kind: str, seed: int, t0: int):
    """entry: 'TR2' | 'BRK' | 'RND'. exit_kind: BASE | MXA | MXB | MXC. Returns daily returns, buys, held stock-days."""
    sig0 = ELIG if entry == "RND" else ENTRY[entry]
    keys = np.random.default_rng(seed).random((T, S)) if entry == "RND" else None
    out = EXIT[exit_kind]
    ret, buys, heldd = np.zeros(T), 0, 0
    held, sell, buy, block = set(), set(), [], np.zeros(S, int)
    for t in range(max(t0, 1), T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        for s in sell:
            block[s] = t + CD if exit_kind != "BASE" else 0
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - COST
            held.add(s)
            buys += 1
        ret[t], heldd = r / N, heldd + len(held)
        sell = {s for s in held if out[t, s]}
        cand = np.flatnonzero(sig0[t] & ~COOL[t] & (block <= t))
        cand = cand[
            np.argsort(keys[t, cand] if keys is not None else ORDER[t, cand], kind="stable")
        ]
        free = N - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret, buys, heldd


def work(args):
    return portfolio(*args)


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


YR = np.asarray(idx.year)
T20 = int(np.argmax(YR >= 2020))
PH = [T20 + k for k in (0, 5, 10, 15)]
K = YR >= 2020
ic, idd, ik = stats(index_ret[K])
EXITS = list(EXIT)
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}; phases start {[str(idx[p].date()) for p in PH]}"
)
DRAWS = int(os.environ.get("STUDY_DRAWS", "60"))
with mp.get_context("fork").Pool(3) as pool:
    jobs = [(e, x, 0, p) for e in ("TR2", "BRK") for x in EXITS for p in PH]
    fixed = dict(zip(jobs, pool.map(work, jobs, chunksize=1), strict=True))
    rnd = {
        x: pool.map(work, [("RND", x, 700 + i, T20) for i in range(DRAWS)], chunksize=2)
        for x in EXITS
    }
print(
    f"\n{'entry':<5}{'exit':<5}{'buys':>6}{'hold d':>8}{'CAGR med':>10}{'CAGR by phase':>26}{'DD med':>8}{'Calmar med':>11}  net by year 2020-24 (median over phases)"
)
M = {}
for e in ("TR2", "BRK"):
    for x in EXITS:
        runs = [fixed[(e, x, 0, p)] for p in PH]
        st = [stats(r[K]) for r, _, _ in runs]
        cg, dd, ca = (float(np.median([q[i] for q in st])) for i in range(3))
        M[(e, x)] = (cg, ca, [q[2] for q in st], [q[0] for q in st])
        buys, hd = (
            float(np.median([b for _, b, _ in runs])),
            float(np.median([h / max(b, 1) for _, b, h in runs])),
        )
        yrs = [
            float(np.median([np.prod(1 + r[YR == y]) - 1 for r, _, _ in runs]))
            for y in range(2020, 2025)
        ]
        print(
            f"{e:<5}{x:<5}{buys:>6.0f}{hd:>8.1f}{100 * cg:>9.1f}%  {' '.join(f'{100 * q[0]:+6.1f}' for q in st):>24}{100 * dd:>7.1f}%{ca:>11.2f}  "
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
        f"  {x:<5} Calmar {np.median(cal):5.2f} [{np.quantile(cal, 0.05):.2f}..{np.quantile(cal, 0.95):.2f}]  CAGR {100 * np.median(cag):5.1f}% [{100 * np.quantile(cag, 0.05):.1f}..{100 * np.quantile(cag, 0.95):.1f}]"
        + ("" if x == "BASE" else f"   beats BASE in {100 * share[x]:.0f}% of draws")
    )
print("\n=== READ (frozen rule)")
for e in ("TR2", "BRK"):
    for x in ("MXA", "MXB", "MXC"):
        wins = sum(q > b for q, b in zip(M[(e, x)][2], M[(e, "BASE")][2], strict=True))
        ok = (
            M[(e, x)][1] > M[(e, "BASE")][1]
            and M[(e, x)][0] >= M[(e, "BASE")][0] - 0.02
            and wins >= 3
            and share[x] >= 0.75
        )
        print(
            f"  {e} {x}: {'HELPS' if ok else 'no evidence'}  [Calmar {M[(e, x)][1]:.2f} vs BASE {M[(e, 'BASE')][1]:.2f}; CAGR {100 * M[(e, x)][0]:.1f}% vs {100 * M[(e, 'BASE')][0]:.1f}%; better Calmar in {wins}/4 phases; beats BASE on {100 * share[x]:.0f}% of random-selection draws]"
        )
