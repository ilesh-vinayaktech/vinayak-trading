# ruff: noqa: E501, E741
"""The owner's JSON strategy TRY_GOLDEN_CROSS_V4 on ALL liquid stocks (2026-11-21, owner request). RESEARCH ONLY.

The JSON, as written: entry ALL of dist_sma_50_200d >= 0.02 (SMA50 at least 2% above SMA200), dist_sma_200d > 0 (close above SMA200), ret_120d > 0; exit ANY of dist_sma_200d <= -0.02 (close at least 2% below SMA200); ranking ret_120d highest first;
15 positions, equal weight (1/15, under the 10% cap), decided every day, rebalance DAILY. 200 sessions of history needed (the JSON's own warm-up).
"All stocks" here = every stock with 20-day average traded value of at least Rs 5 crore in the Kite bars (about 2,000 names), not the Nifty 200 members the platform's JSON runner uses; fills at the next open, DB cost at entry, flat start 2020-01-01, idle cash earns 0.
PERIODS: 2020-2024 (development) and 2025-01-01 to the latest bar. The owner decided on 2026-11-21 that a JSON strategy is evaluated to today, so for THIS strategy the 2025+ dates are not untouched; they are reported separately and labelled.
CONTROL (STUDY_DRAWS draws, default 60): the same exit on random selections (any liquid stock, random order, 15 slots). Frozen read: the strategy HAS AN EDGE in a period if its Calmar is above the 95th percentile of the random draws in that period AND its net CAGR beats the equal-weight liquid index. One strategy, two periods, no tuning.
usage: study_json_golden_v4.py [--db URL]"""

import argparse
import json
import multiprocessing as mp
import os
import sys
from datetime import date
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
END = date(
    2026, 11, 21
)  # OWNER DECISION 2026-11-21: a strategy written as JSON is evaluated to the latest bar (the 2025 onward dates are not untouched for it)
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


N = 15
ready200 = C.notna().cumsum() >= 200
SMA50, SMA200 = C.rolling(50).mean(), C.rolling(200).mean()
GAP = SMA50 / SMA200 - 1
D200 = C / SMA200 - 1
RET120 = C.pct_change(120)
ENTRY = ((GAP >= 0.02) & (D200 > 0) & (RET120 > 0) & liq & ready200).to_numpy()
EXIT = (D200 <= -0.02).to_numpy()
ORDER = -np.nan_to_num(RET120.to_numpy(float), nan=-9.0)
ELIG_ALL = (liq & ready200).to_numpy()


def portfolio(mode, seed, t0):
    keys = np.random.default_rng(seed).random((T, S)) if mode == "RND" else None
    sig0 = ELIG_ALL if mode == "RND" else ENTRY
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
        sell = {s for s in held if EXIT[t, s]}
        cand = np.flatnonzero(sig0[t])
        cand = (
            cand[np.argsort(keys[t, cand], kind="stable")]
            if keys is not None
            else cand[np.argsort(ORDER[t, cand], kind="stable")]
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
PERIODS = {
    "2020-24 (development)": (YR >= 2020) & (YR <= 2024),
    "2025 to today (owner-authorised for JSON)": YR >= 2025,
    "2020 to today": YR >= 2020,
}
print(
    f"panel {T} sessions to {idx[-1].date()} x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip"
)
with mp.get_context("fork").Pool(3) as pool:
    r0, buys, hd = pool.map(work, [("GC", 0, T20)])[0]
    DRAWS = int(os.environ.get("STUDY_DRAWS", "60"))
    rnd = pool.map(work, [("RND", 300 + i, T20) for i in range(DRAWS)], chunksize=2)
print(
    f"\nGC4: {buys} buys, mean hold {hd / max(buys, 1):.1f} sessions, mean invested {100 * hd / (N * (YR >= 2020).sum()):.0f}% of slots"
)
for name, m in PERIODS.items():
    cg, dd, ca = stats(r0[m])
    ic, idd, ik = stats(index_ret[m])
    cal = np.array([stats(x[0][m])[2] for x in rnd])
    cag = np.array([stats(x[0][m])[0] for x in rnd])
    q95 = float(np.quantile(cal, 0.95))
    yrs = sorted(set(YR[m]))
    by = " ".join(f"{y}:{100 * (np.prod(1 + r0[YR == y]) - 1):+.0f}" for y in yrs)
    ok = ca > q95 and cg > ic
    print(f"\n[{name}] {int(m.sum())} sessions")
    print(
        f"  GC4     net CAGR {100 * cg:6.1f}%  DD {100 * dd:6.1f}%  Calmar {ca:5.2f}   by year {by}"
    )
    print(
        f"  index   net CAGR {100 * ic:6.1f}%  DD {100 * idd:6.1f}%  Calmar {ik:5.2f}  (equal-weight liquid stocks)"
    )
    print(
        f"  random  Calmar median {np.median(cal):.2f} [5-95: {np.quantile(cal, 0.05):.2f}..{q95:.2f}]  CAGR median {100 * np.median(cag):.1f}% [{100 * np.quantile(cag, 0.05):.1f}..{100 * np.quantile(cag, 0.95):.1f}]  (same exit, random stocks)"
    )
    print(
        f"  READ: {'HAS AN EDGE' if ok else 'no evidence'}  [Calmar {ca:.2f} vs random 95th {q95:.2f}; CAGR {100 * cg:.1f}% vs index {100 * ic:.1f}%; beats {100 * np.mean(ca > cal):.0f}% of random draws on Calmar]"
    )
