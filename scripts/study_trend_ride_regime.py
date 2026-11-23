# ruff: noqa: E501, E741
"""Trend ride v2 with NO TRADING IN A SIDEWAYS MARKET (2026-11-21). RESEARCH ONLY, development data only (Kite bars before the holdout start; this script cannot read the holdout).

Owner question: "try Trend ride v2, do not trade in sideways market, and see how this strategy does". Frozen before the first run:
  BASE  = trend ride v2 exactly as in study_hold_strong.py (NEW breakout: STRONG gate, patient exit, 20-session cooldown), N=10 slots, equal weight, DB cost at entry.
  A     = BASE, but no NEW entry when the market regime on the signal day is SIDEWAYS (held names are kept).
  B     = A, and every held name is also sold (next open) while the regime is SIDEWAYS: flat in sideways.
  Regime = `market_regime_daily.trend` (BULL / SIDEWAYS / BEAR / UNKNOWN) on the signal day, known at that day's close (index vs its 200/50-day averages and the share of stocks above their own 200-day); UNKNOWN counts as not sideways.
  PLACEBO = the sideways mask circularly shifted by a random offset (60+ sessions, 12 draws, seed 7), same streak lengths, applied as rule A: does A beat "just trading on fewer days"?
Also printed: BASE's net return per regime of the day (how it does in each kind of market).
Read: A/B PASS needs net Calmar above BASE AND above the 75th percentile of the placebo AND net CAGR within 2 points of BASE or better AND positive years not fewer than BASE. Anything else is no evidence; one development period, 5 test years, a lead at best.
usage: study_trend_ride_regime.py [--db URL]"""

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
END, FIRST, YEARS = LOCK["holdout_start"], 2020, range(2020, 2025)  # the holdout is never read
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
    reg = dict(
        conn.execute("SELECT day, trend FROM market_regime_daily WHERE day < %s", (END,)).fetchall()
    )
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
trend = np.array([reg.get(x.date() if hasattr(x, "date") else x, "UNKNOWN") for x in C.index])
SIDE = trend == "SIDEWAYS"


def portfolio(sig, out, cost):
    ret, invested, buys = np.zeros(T), np.zeros(T), 0
    held, sell, buy, block = set(), set(), [], np.zeros(S, int)
    for t in range(1, T):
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
        sell = {s for s in held if out[t, s]}
        cand = np.flatnonzero(sig[t] & (block <= t))
        cand = [int(s) for s in cand[np.argsort(ORDER[t, cand], kind="stable")] if s not in held]
        free = N - (len(held) - len(sell))
        buy = [s for s in cand if t + 1 < T and np.isfinite(o[t + 1, s])][: max(free, 0)]
    return ret, invested, buys


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


keep = np.asarray(idx.year >= FIRST)
ic, idd, ik = stats(index_ret[keep])
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index (equal-weight liquid) CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
kt = trend[keep]
print(
    "regime share of days 2020-24: "
    + ", ".join(
        f"{k} {100 * np.mean(kt == k):.0f}%" for k in ("BULL", "SIDEWAYS", "BEAR", "UNKNOWN")
    )
)


def run(name, sig, out):
    r, inv, buys = portfolio(sig, out, COST)
    cg, dd, ca = stats(r[keep])
    yrs = [np.prod(1 + r[np.asarray(idx.year == y)]) - 1 for y in YEARS]
    print(
        f"{name:<8}{buys:>6} buys  net CAGR {100 * cg:6.1f}%  DD {100 * dd:6.1f}%  Calmar {ca:5.2f}  invested {100 * inv[keep].mean():3.0f}%  years "
        + " ".join(f"{100 * y:+.0f}" for y in yrs)
    )
    return r, cg, ca, sum(y > 0 for y in yrs)


base, bcg, bca, byr = run("BASE", SIG, OUT)
ra, acg, aca, ayr = run("A", SIG & ~SIDE[:, None], OUT)
rb, bcg2, bca2, byr2 = run("B", SIG & ~SIDE[:, None], OUT | SIDE[:, None])

print("\nBASE net return by the regime of the day (annualised, 2020-24; mean daily x 252):")
for k in ("BULL", "SIDEWAYS", "BEAR"):
    m = keep & (trend == k)
    print(
        f"  {k:<9} {int(m.sum()):>5} days  {100 * 252 * base[m].mean():+7.1f}%/yr   index {100 * 252 * index_ret[m].mean():+7.1f}%/yr   invested-weighted n/a"
    )

rng, plc = np.random.default_rng(7), []
for _ in range(12):
    sh = int(rng.integers(60, T - 60))
    mask = np.roll(SIDE, sh)
    r, _, _ = portfolio(SIG & ~mask[:, None], OUT, COST)
    plc.append(stats(r[keep])[2])
q75, med = float(np.quantile(plc, 0.75)), float(np.median(plc))
print(
    f"\nPLACEBO (sideways mask shifted, rule A) Calmar: median {med:.2f}, 75th pct {q75:.2f}, min {min(plc):.2f}, max {max(plc):.2f}"
)
for nm, cg, ca, yr in (("A", acg, aca, ayr), ("B", bcg2, bca2, byr2)):
    ok = ca > bca and ca > q75 and cg >= bcg - 0.02 and yr >= byr
    print(
        f"VERDICT {nm}: {'PASS' if ok else 'FAIL'}  [Calmar {ca:.2f} vs BASE {bca:.2f} vs placebo 75th {q75:.2f}; net CAGR {100 * cg:.1f}% vs BASE {100 * bcg:.1f}%; positive years {yr} vs BASE {byr}]"
    )
