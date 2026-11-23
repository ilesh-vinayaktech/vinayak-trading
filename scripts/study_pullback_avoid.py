# ruff: noqa: E501, E741
"""Trend pullback v2: can we AVOID the dips that whipsaw? (2026-11-21, owner chart of TITAN: "can we avoid such trade or sell early?"). RESEARCH ONLY, development data only (before the holdout).

On TITAN the strategy's last seven trades (2024-26) were six losers of -1.9% to -4.6% held 5-13 sessions and one +5.2% winner: a dip is bought, keeps falling, the 3-closes-under-EMA50 exit fires. Selling EARLY was already tested (13 sell rules in study_early_sell.py: all worse; a 2%-from-the-high stop and two lower lows in study_trend_ride_exits.py: both far worse), so this tests AVOIDING.
BASE = trend_pullback v2 exactly as in study_hold_strong.py (close over SMA200 and 5-day RSI under 30, STRONG gate: uptrend, within 10% of the 252-session high, 126-session return in the top 20%, not cooling; patient exit), N slots (STUDY_SLOTS, default 10), equal weight, DB cost at entry, next-open fills, flat start 2020-01-01.
Avoid-filters, each added to BASE's entry, frozen before the run:
  F_ER    the stock is trending, not choppy: Kaufman efficiency ratio over 60 sessions (|close - close[-60]| / sum of |daily changes|) >= 0.20
  F_ADX   ADX(14) >= 20
  F_BOUNCE wait for the dip to turn: the RSI was under 30 yesterday and today closes up on the day (close > prior close and > open)
  F_SLOPE a stronger uptrend: EMA50 at least 2% above its value 20 sessions ago
  F_MKT   the market is not SIDEWAYS or BEAR on the signal day (`market_regime_daily.trend`)
Per arm: net CAGR / drawdown / Calmar, buys, mean hold, and the WHIPSAW RATE = share of trades sold within 10 sessions at a loss. CONTROL: random selection among all liquid stocks with the same patient exit (STUDY_DRAWS draws, default 60).
Frozen read: a filter HELPS if its Calmar beats BASE's AND its whipsaw rate is lower AND its net CAGR is within 2 points of BASE or better AND it beats the random 95th percentile Calmar. One dev period; five looks.
usage: study_pullback_avoid.py [--db URL]"""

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
    mr = conn.execute(
        "SELECT day, trend FROM market_regime_daily WHERE day < %s", (END,)
    ).fetchall()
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


ELIG_ALL = (liq & ready).to_numpy()
delta = C.diff()
g5, l5 = (
    delta.clip(lower=0).ewm(alpha=1 / 5, adjust=False).mean(),
    (-delta.clip(upper=0)).ewm(alpha=1 / 5, adjust=False).mean(),
)
RSI5 = 100 - 100 / (1 + g5 / l5.replace(0, np.nan))
SMA200 = C.rolling(200).mean()
strong_ = strong  # from the prep: uptrend, within NEAR of the 252-high, 126-session return top 20%
BASE = (C > SMA200) & (RSI5 < 30) & strong_ & ~COOL & liq & ready
er = (C - C.shift(60)).abs() / C.diff().abs().rolling(60).sum()
tr_ = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
up_m, dn_m = H.diff(), -L.diff()
pdm, mdm = ((up_m > dn_m) & (up_m > 0)) * up_m, ((dn_m > up_m) & (dn_m > 0)) * dn_m
atr14 = tr_.ewm(alpha=1 / 14, adjust=False).mean()
pdi, mdi = (
    100 * pdm.ewm(alpha=1 / 14, adjust=False).mean() / atr14,
    100 * mdm.ewm(alpha=1 / 14, adjust=False).mean() / atr14,
)
ADX = (
    (100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan))
    .ewm(alpha=1 / 14, adjust=False)
    .mean()
)
trend_ = np.array([dict(mr).get(x.date() if hasattr(x, "date") else x, "UNKNOWN") for x in C.index])
MKT_OK = ~np.isin(trend_, ["SIDEWAYS", "BEAR"])
ARMS = {
    "BASE": BASE.to_numpy(),
    "F_ER": (BASE & (er >= 0.20)).to_numpy(),
    "F_ADX": (BASE & (ADX >= 20)).to_numpy(),
    "F_BOUNCE": ((C > C.shift(1)) & (C > O) & (RSI5.shift(1) < 30) & (C > SMA200) & strong_ & ~COOL & liq & ready).to_numpy(),
    "F_SLOPE": (BASE & (ema50 >= 1.02 * ema50.shift(20))).to_numpy(),
    "F_MKT": BASE.to_numpy() & MKT_OK[:, None],
}  # fmt: skip
ORDER0 = ORDERS["R0"]
COOLN = COOL.to_numpy(bool)


def portfolio(arm, seed, t0):
    rand = arm == "RND"
    sig0 = ELIG_ALL if rand else ARMS[arm]
    keys = np.random.default_rng(seed).random((T, S)) if rand else None
    ret, trades, heldd = np.zeros(T), [], 0
    held, sell, buy = set(), set(), []
    ent = {}
    for t in range(max(t0, 1), T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        for s in sell:
            trades.append((t - ent[s][0], o[t, s] / ent[s][1] - 1))
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - COST
            held.add(s)
            ent[s] = (t, o[t, s])
        ret[t], heldd = r / N, heldd + len(held)
        sell = {s for s in held if OUT[t, s]}
        gate = sig0[t] & ~COOLN[t] if rand else sig0[t]
        cand = np.flatnonzero(gate)
        cand = (
            cand[np.argsort(keys[t, cand], kind="stable")]
            if rand
            else cand[np.argsort(ORDER0[t, cand], kind="stable")]
        )
        free = N - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret, trades, heldd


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
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; index CAGR {100 * ic_:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
names = list(ARMS)
with mp.get_context("fork").Pool(3) as pool:
    fx = dict(zip(names, pool.map(work, [(a, 0, T20) for a in names], chunksize=1), strict=True))
    DRAWS = int(os.environ.get("STUDY_DRAWS", "60"))
    rnd = pool.map(work, [("RND", 500 + i, T20) for i in range(DRAWS)], chunksize=2)
cal = np.array([stats(x[0][K])[2] for x in rnd])
q95 = float(np.quantile(cal, 0.95))
print(
    f"\n{'arm':<10}{'buys':>6}{'hold d':>8}{'whipsaw%':>9}{'win%':>6}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}  net by year 2020-24"
)
M = {}
for a, (r, trs, _hd) in fx.items():
    cg, dd, ca = stats(r[K])
    whip = 100 * np.mean([(h <= 10 and x < 0) for h, x in trs]) if trs else float("nan")
    win = 100 * np.mean([x > 0 for _, x in trs]) if trs else float("nan")
    M[a] = (cg, ca, whip)
    yrs = [np.prod(1 + r[YR == y]) - 1 for y in range(2020, 2025)]
    print(
        f"{a:<10}{len(trs):>6}{np.mean([h for h, _ in trs]) if trs else 0:>8.1f}{whip:>9.0f}{win:>6.0f}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}  "
        + " ".join(f"{100 * y:+.0f}" for y in yrs)
    )
print(
    f"\nRANDOM selections with the patient exit ({DRAWS} draws): Calmar median {np.median(cal):.2f}, 95th pct {q95:.2f}"
)
print("\n=== READ (frozen rule)")
for a in names[1:]:
    ok = (
        M[a][1] > M["BASE"][1]
        and M[a][2] < M["BASE"][2]
        and M[a][0] >= M["BASE"][0] - 0.02
        and M[a][1] > q95
    )
    print(
        f"  {a:<10}{'HELPS' if ok else 'no evidence':<12}[Calmar {M[a][1]:.2f} vs BASE {M['BASE'][1]:.2f}; whipsaw {M[a][2]:.0f}% vs {M['BASE'][2]:.0f}%; CAGR {100 * M[a][0]:.1f}% vs {100 * M['BASE'][0]:.1f}%; random 95th {q95:.2f}]"
    )
