# ruff: noqa: E501, E741
"""MULTI-TIMEFRAME test (2026-11-22). RESEARCH ONLY, development data only (Kite bars before the holdout start; the holdout is never read).
One pre-registered rule: the frozen breakout entry (B: close above the highest close of the previous 20 sessions, eligible, not cooling) with and without a WEEKLY trend filter W:
last COMPLETED weekly close above its 20-week average and that average above its value 4 weeks earlier. Same patient exit, cooldown, equal weight, DB cost, flat start 2020-01-01, 126-session return order, slots STUDY_SLOTS (run 10 and 20).
Also random-order twins (STUDY_DRAWS draws, default 100) for both arms.
Frozen read: W HELPS only if, at BOTH 10 and 20 slots, return-order Calmar(BW) - Calmar(B) > +0.10, BW CAGR beats B in at least 4 of 5 years 2020-24, and BW's random-order median Calmar also beats B's. Otherwise W adds nothing. One development period; descriptive.
usage: study_mtf_weekly.py [--db URL]"""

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


wk = C.set_axis(idx).resample("W-FRI").last()
wma = wk.rolling(20).mean()
W = ((wk > wma) & (wma > wma.shift(4))).shift(
    1
)  # shift(1): only weeks completed before the week of the session
W = (
    W.reindex(idx, method="ffill")
    .fillna(False)
    .astype(bool)
    .reindex(columns=C.columns, fill_value=False)
    .to_numpy()
)
ARMS = {
    "SB": (sig_of("B"), ORDER0),
    "SBW": (sig_of("B") & W, ORDER0),
    "RB": (sig_of("B"), None),
    "RBW": (sig_of("B") & W, None),
}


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
    fixed = dict(
        zip(
            ["SB", "SBW"],
            pool.map(work, [("SB", 0, T20), ("SBW", 0, T20)], chunksize=1),
            strict=True,
        )
    )
    rnd = {
        k: pool.map(work, [(k, 100 + i, T20) for i in range(DRAWS)], chunksize=4)
        for k in ("RB", "RBW")
    }
cal = {}
print(
    f"\n{'arm':<5}{'buys':>6}{'invest%':>8}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}  net by year 2020-24"
)
for k, (r, inv, buys) in fixed.items():
    cg, dd, ca = stats(r[K])
    cal[k] = (cg, ca)
    yrs = [np.prod(1 + r[YR == y]) - 1 for y in range(2020, 2025)]
    print(
        f"{k:<5}{buys:>6}{100 * inv[K].mean():>8.0f}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}  "
        + " ".join(f"{100 * y:+.0f}" for y in yrs)
    )
rc = {}
for k, v in rnd.items():
    c_ = np.array([stats(x[0][K])[2] for x in v])
    g_ = np.array([stats(x[0][K])[0] for x in v])
    rc[k] = np.median(c_)
    print(
        f"{k:<5} random order: CAGR {100 * np.median(g_):5.1f}% Calmar median {np.median(c_):.2f} [{np.quantile(c_, 0.05):.2f}..{np.quantile(c_, 0.95):.2f}]; buys {np.mean([x[2] for x in v]):.0f}"
    )
yb = [np.prod(1 + fixed["SB"][0][YR == y]) - 1 for y in range(2020, 2025)]
yw = [np.prod(1 + fixed["SBW"][0][YR == y]) - 1 for y in range(2020, 2025)]
d = cal["SBW"][1] - cal["SB"][1]
wins = sum(w > b for w, b in zip(yw, yb, strict=True))
print(
    f"\nslots {N}: Calmar change from W {d:+.2f}; BW beats B in {wins} of 5 years; random-order median Calmar change {rc['RBW'] - rc['RB']:+.2f}"
)
print(
    f"slots {N} read: {'W HELPS (needs the same at the other slot count)' if d > 0.10 and wins >= 4 and rc['RBW'] > rc['RB'] else 'W adds nothing here'}"
)
