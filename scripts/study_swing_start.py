# ruff: noqa: E731, E741
# ruff: noqa: E501
"""Swing-start study (2026-11-20): can anything visible EARLY tell a stock about to swing up 30%+ from one that just wiggles? RESEARCH ONLY.

Owner: the strategies catch only the late part of big swings (as built, the entry fires at 62% of the swing with 19% of the gain left); find the start.
Not study_swing_dataset.py (that one is 10 sessions, ATR barriers, one feature at a time).
Label (per stock and day t, no look-ahead in the signal): buy at the next open E; follow the CLOSES for 120 sessions; HIT = a close >= E*1.30 comes before a close <= E*0.85.
Payoff of a signal: the close on the day of the first barrier touched (gaps through count), else the close at session 120; minus the round-trip cost.
Signals (fixed here BEFORE the first run; 8 tested, so the bar is high): see SIGNALS. Same-stock signals within 20 sessions of an earlier one are dropped (clusters).
PASS (a signal passes only if ALL hold): >= 300 signals; HIT rate >= 40% AND >= 1.5x the unconditional HIT rate; mean net payoff >= +3% a signal;
net payoff positive in >= 4 of the 5 years 2020-24; HIT rate above the unconditional rate of that year in every year with >= 30 signals.
Development years 2020-24 ONLY (the 2025-26 holdout is never read). Liquid stocks only. usage: study_swing_start.py [--db URL]"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from numpy.lib.stride_tricks import sliding_window_view

os.environ.setdefault("STUDY_ORDER_VALUE", "10000")
from study_common import BARS, Costs, describe, flat_cost  # noqa: E402,I001

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
END = json.loads(
    (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
)["holdout_start"]
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
    print(describe(Costs(conn)))
d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
O, H, L, C, V = (
    d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
)  # noqa: E741
T, S = C.shape
idx = pd.DatetimeIndex(C.index)
YEAR = np.asarray(idx.year)
UP, DOWN, WIN, LOCK = 1.30, 0.85, 120, 20
COST = flat_cost()
liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
base = liq & (C.notna().cumsum() >= 252)
pc = C.shift(1)
ema50, sma200 = C.ewm(span=50, adjust=False).mean(), C.rolling(200).mean()
rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
up = (C > ema50) & (ema50 > ema50.shift(10) * 1.005)
hi252 = C.rolling(252).max()
range40 = (H.rolling(40).max() - L.rolling(40).min()) / C  # width of the last 40 sessions' range
tight = range40.shift(1) <= 0.30  # the range BEFORE today was narrow
brk60 = C > pc.rolling(60).max()
vol_x = V > 1.5 * V.rolling(50).mean()
reclaim = (C > sma200) & (pc <= sma200.shift(1))
rs_rise = (rs >= 0.60) & (rs - rs.shift(20) >= 0.20)
SIGNALS = {
    "A existing ride entry (as built)": (C > pc.rolling(20).max())
    & up
    & (C >= 0.9 * hi252)
    & (rs >= 0.8),
    "B 60d breakout": brk60,
    "C tight base + 60d breakout": tight & brk60,
    "D tight base + breakout + volume 1.5x": tight & brk60 & vol_x,
    "E reclaim 200d average": reclaim,
    "F reclaim 200d + volume 1.5x": reclaim & vol_x,
    "G RS rising (>=60% rank, +20 in 20d)": rs_rise,
    "H tight + breakout + volume + RS>=50%": tight & brk60 & vol_x & (rs >= 0.5),
}


def outcomes():
    """For every stock-day t: (valid, hit, payoff before cost). Buy the open of t+1; barriers on the closes of sessions t+1 .. t+WIN."""
    valid, hit, pay = (np.zeros((T, S), dtype=t) for t in (bool, bool, float))
    o, c = O.to_numpy(float), C.to_numpy(float)
    n = T - WIN - 1
    for s in range(S):
        w = sliding_window_view(c[1:, s], WIN)[:n]  # row t = closes of sessions t+1 .. t+WIN
        e = o[1 : 1 + n, s]
        ok = np.isfinite(e) & np.isfinite(w).all(axis=1)
        with np.errstate(invalid="ignore"):
            up_hit, dn_hit = w >= e[:, None] * UP, w <= e[:, None] * DOWN
        iu = np.where(up_hit.any(axis=1), up_hit.argmax(axis=1), WIN)
        idn = np.where(dn_hit.any(axis=1), dn_hit.argmax(axis=1), WIN)
        first = np.minimum(iu, idn)
        px = w[
            np.arange(n), np.minimum(first, WIN - 1)
        ]  # first == WIN (no barrier): the last close, which is index WIN-1
        valid[:n, s], hit[:n, s] = ok, (iu < idn) & ok
        pay[:n, s] = np.where(ok, px / np.where(ok, e, 1) - 1, 0)
    return valid, hit, pay


valid, hit, pay = outcomes()
yrs = np.arange(2020, 2025)
pool = valid & base.to_numpy() & (YEAR >= 2020)[:, None]
print(
    f"panel {T} sessions x {S} stocks (to {idx[-1].date()}, holdout unread); label: +{UP - 1:.0%} before {DOWN - 1:.0%} on closes within {WIN} sessions; cost {100 * COST:.2f}%"
)
uncond = {y: hit[pool & (YEAR == y)[:, None]].mean() for y in yrs}
print(
    f"unconditional HIT rate (every liquid stock-day): {100 * hit[pool].mean():.1f}%  by year "
    + " ".join(f"{y}:{100 * uncond[y]:.0f}%" for y in yrs)
    + f"  mean payoff {100 * pay[pool].mean():+.2f}%"
)
print(
    f"\n{'signal':<42}{'n':>6}{'HIT%':>6}{'lift':>6}{'mean net%':>10}{'median%':>8}  HIT%(n) by year 2020-24{'':<28}net% by year   VERDICT"
)
for name, sig in SIGNALS.items():
    m = sig.to_numpy() & pool
    picks = []
    for s in range(S):  # drop same-stock signals inside LOCK sessions of an accepted one
        last = -(10**9)
        for t in np.flatnonzero(m[:, s]):
            if t - last >= LOCK:
                picks.append((t, s))
                last = t
    if not picks:
        print(f"{name:<42}{0:>6}")
        continue
    t_, s_ = (np.array(v) for v in zip(*picks, strict=True))
    h, p, y = hit[t_, s_], pay[t_, s_] - COST, YEAR[t_]
    by_h = {
        yy: (h[y == yy].mean() if (y == yy).any() else np.nan, int((y == yy).sum())) for yy in yrs
    }
    by_p = {yy: (p[y == yy].mean() if (y == yy).any() else np.nan) for yy in yrs}
    lift = h.mean() / hit[pool].mean()
    ok = (
        len(h) >= 300
        and h.mean() >= 0.40
        and lift >= 1.5
        and p.mean() >= 0.03
        and sum(by_p[yy] > 0 for yy in yrs) >= 4
        and all(by_h[yy][0] > uncond[yy] for yy in yrs if by_h[yy][1] >= 30)
    )
    print(
        f"{name:<42}{len(h):>6}{100 * h.mean():>6.1f}{lift:>6.2f}{100 * p.mean():>10.2f}{100 * np.median(p):>8.1f}  "
        + " ".join(f"{100 * by_h[yy][0]:>3.0f}({by_h[yy][1]})" for yy in yrs)
        + "  "
        + " ".join(f"{100 * by_p[yy]:+.0f}" for yy in yrs)
        + f"   {'PASS' if ok else 'FAIL'}"
    )
