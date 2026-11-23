# ruff: noqa: E501, E741
"""Trend ride v2: WHICH passing stock to buy when more pass than there are free slots (2026-11-21). RESEARCH ONLY, development data only (Kite bars before the holdout start; this script cannot read the holdout).

Owner question: "run the entire strategy, but when all stocks pass the strategy choose the stock with the highest swing score at that time; same run, but choose the Rise odds score".
Frozen before the first run. Everything is trend ride v2 exactly as in study_hold_strong.py (NEW breakout: STRONG gate, patient exit, 20-session cooldown), 10 slots, equal weight, DB cost at entry. ONLY the order of the candidates changes:
  R0 = strongest 126-session return first (what v2 does today).
  R1 = highest swing score first: `stock_score_history.score` (0-100), the latest weekly row on or before the signal day and at most 10 calendar days old (the platform's own rule); a stock with no figure goes last.
  R2 = highest Rise odds first: `rise_odds` kind 'rel' horizon 5 (beats the market over 5 sessions), `pct` on the signal day; no figure goes last. Rise odds exist from 2023-01-02 (each year scored by a model trained to the year's start, so out of sample).
  RANDOM = random order, 8 draws (seed 7): what any ordering gives by luck.
Windows: W1 = 2020-2024 (R0, R1, RANDOM); W2 = 2023-2024 (R0, R1, R2, RANDOM), the only window where all three exist. Every variant starts flat on the first session of its window, so they are comparable.
Read: R1/R2 PASS needs net Calmar above R0 AND above the 75th percentile of RANDOM AND net CAGR at or above R0, in the same window. Anything else is no evidence. Caveats: the swing score's quality part uses fundamentals that exist only for today's Nifty 500 (hindsight, see fundamentals-universe-bias); W2 is two years; ordering only matters on days with more candidates than free slots (the count of such days is printed).
usage: study_trend_ride_scores.py [--db URL]"""

import argparse
import json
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
N, CD, NEAR = 10, 20, 0.90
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


def portfolio(order, cost, t0):
    ret, invested, buys, scored, crowded = np.zeros(T), np.zeros(T), 0, 0, 0
    held, sell, buy, block = set(), set(), [], np.zeros(S, int)
    for t in range(max(t0, 1), T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - cost
            held.add(s)
            buys += 1
        ret[t], invested[t] = r / N, len(held) / N
        sell = {s for s in held if OUT[t, s]}
        cand = np.flatnonzero(SIG[t] & (block <= t))
        cand = [int(s) for s in cand[np.argsort(order[t, cand], kind="stable")] if s not in held]
        free = N - (len(held) - len(sell))
        crowded += len(cand) > max(free, 0)
        buy = [s for s in cand if t + 1 < T and np.isfinite(o[t + 1, s])][: max(free, 0)]
        scored += sum(np.isfinite(SWING[t, s]) for s in buy) * 1000 + sum(
            np.isfinite(RISE[t, s]) for s in buy
        )  # packed: swing figures * 1000 + rise figures
    return ret, invested, buys, scored, crowded


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


def window(name, first_year):
    t0 = int(np.argmax(np.asarray(idx.year >= first_year)))
    keep = np.arange(T) >= t0
    yrs_ = list(range(first_year, 2025))
    ic, idd, ik = stats(index_ret[keep])
    print(
        f"\n== {name}: {first_year}-2024, starts flat {idx[t0].date()}; index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
    )
    out = {}
    for k in [x for x in ("R0", "R1", "R2") if first_year >= 2023 or x != "R2"]:
        r, inv, buys, sc_, crowd = portfolio(ORDERS[k], COST, t0)
        cg, dd, ca = stats(r[keep])
        yrs = [np.prod(1 + r[np.asarray(idx.year == y)]) - 1 for y in yrs_]
        have = sc_ // 1000 if k == "R1" else sc_ % 1000
        cov = f"  figure on {100 * have / max(buys, 1):3.0f}% of buys" if k != "R0" else ""
        print(
            f"{k:<7}{buys:>5} buys  net CAGR {100 * cg:6.1f}%  DD {100 * dd:6.1f}%  Calmar {ca:5.2f}  invested {100 * inv[keep].mean():3.0f}%  years "
            + " ".join(f"{100 * y:+.0f}" for y in yrs)
            + cov
        )
        out[k] = (cg, ca, sum(y > 0 for y in yrs))
    print(f"days with more candidates than free slots (order matters): {crowd}")
    rng, rc, rg = np.random.default_rng(7), [], []
    for _ in range(8):
        order = np.argsort(rng.random((T, S)), axis=1).astype(float)
        r = portfolio(order, COST, t0)[0]
        cg, _, ca = stats(r[keep])
        rc.append(ca)
        rg.append(cg)
    q75 = float(np.quantile(rc, 0.75))
    print(
        f"RANDOM order (8 draws) Calmar median {np.median(rc):.2f}, 75th pct {q75:.2f}, min {min(rc):.2f}, max {max(rc):.2f}; net CAGR median {100 * np.median(rg):.1f}%"
    )
    for k in [x for x in out if x != "R0"]:
        cg, ca, yr = out[k]
        ok = ca > out["R0"][1] and ca > q75 and cg >= out["R0"][0]
        print(
            f"VERDICT {name} {k}: {'PASS' if ok else 'FAIL'}  [Calmar {ca:.2f} vs R0 {out['R0'][1]:.2f} vs random 75th {q75:.2f}; net CAGR {100 * cg:.1f}% vs R0 {100 * out['R0'][0]:.1f}%; positive years {yr} vs R0 {out['R0'][2]}]"
        )


window("W1", 2020)
window("W2", 2023)
