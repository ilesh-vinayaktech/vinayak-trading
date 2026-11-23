# ruff: noqa: E501, E741
"""Trend ride v2 controls: is it ORDERING, SELECTION, or luck? (2026-11-21, after an owner review of study_trend_ride_scores.py). RESEARCH ONLY, development data only (Kite bars before the holdout start).

Owner review points, checked before use: (A) 8 random draws are too few: right, so 500 here (STUDY_DRAWS); (B) stability across 2020-21 / 2022 / 2023 / 2024: right; (C) selection vs ordering: right, with one correction: v2 does not pick "the top 20 stocks", it
FILTERS (the STRONG gate + a fresh 20-session breakout) and then ORDERS the filtered names by 126-session return; so (C) removes the gate: any eligible stock (liquid, 252 sessions of history, not cooling) can be bought. Everything else is identical:
STRONG-less arms still use v2's patient exit (3 closes under EMA50 or the 4 ATR chandelier), the 20-session cooldown, equal weight, N slots (STUDY_SLOTS, default 10), the DB cost, flat start.
Arms (all from 2020-01-01, continuous; Rise-odds arms from 2023-01-02):
  V2        gate + highest 126-session return first (v2 as it is).
  ORDRAND   gate + random order (500 draws): is v2's ORDER better than luck?
  SELRAND   NO gate, random eligible stocks, random order (500 draws): is v2's SELECTION better than luck?
  SELMOM    no gate, highest 126-session return among all eligible stocks (momentum alone, to see what the gate adds).
  SELSWING  no gate, highest swing score among eligible stocks with a score (platform rule: latest weekly row, max 10 days old).
  GATESWING gate + swing-score order (the earlier R1).
  SELRISE   no gate, highest Rise odds (rel, h5) among eligible stocks, from 2023 (own flat start, with its own V2 and random draws).
Metrics per period (2020-24, 2020-21, 2022, 2023, 2024; sub-periods are slices of the same continuous run): net CAGR, max drawdown, Calmar, and for v2 vs each random distribution the share of random portfolios v2 beats.
Frozen read: ORDER has skill if v2 beats >= 95% of ORDRAND on CAGR and on Calmar over 2020-24; SELECTION has skill if v2 beats >= 95% of SELRAND on both; STABLE if v2's Calmar is above the ORDRAND median in >= 3 of the 4 sub-periods; SELSWING / SELRISE help only if their Calmar is above v2's AND above the 95th percentile of SELRAND.
Caveats: one development period; sub-periods are short; swing score quality part uses hindsight-universe fundamentals; the random draws share one data panel, so they are not independent of the market.
usage: study_trend_ride_controls.py [--db URL]"""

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
DRAWS = int(os.environ.get("STUDY_DRAWS", "500"))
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
FIN_SW, FIN_RI, FIN_RS = np.isfinite(SWING), np.isfinite(RISE), np.isfinite(RS)
ARMS = {  # arm -> (candidate mask, order matrix or None for random)
    "V2": (SIG, ORDERS["R0"]), "ORDRAND": (SIG, None), "SELRAND": (ELIG, None), "SELMOM": (ELIG & FIN_RS, ORDERS["R0"]),
    "SELSWING": (ELIG & FIN_SW, ORDERS["R1"]), "GATESWING": (SIG, ORDERS["R1"]), "SELRISE": (ELIG & FIN_RI, ORDERS["R2"]),
}  # fmt: skip


def portfolio(arm, seed, t0):
    sig, order = ARMS[arm]
    rng = np.random.default_rng(seed)
    ret = np.zeros(T)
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
        ret[t] = r / N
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
    return ret


def work(a):
    return portfolio(*a)


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


YR = np.asarray(idx.year)
PERIODS = {
    "2020-24": (2020, 2024),
    "2020-21": (2020, 2021),
    "2022": (2022, 2022),
    "2023": (2023, 2023),
    "2024": (2024, 2024),
}
mask = lambda p: (YR >= PERIODS[p][0]) & (YR <= PERIODS[p][1])  # noqa: E731
T20 = int(np.argmax(YR >= 2020))
T23 = int(np.argmax(YR >= 2023))
print(
    f"panel {T} sessions x {S} stocks; slots {N}; cost {100 * COST:.2f}% a round trip; random draws {DRAWS}"
)
with mp.get_context("fork").Pool(3) as pool:
    fixed = {k: portfolio(k, 0, T20) for k in ("V2", "SELMOM", "SELSWING", "GATESWING")}
    jobs = [("ORDRAND", 1000 + i, T20) for i in range(DRAWS)] + [
        ("SELRAND", 5000 + i, T20) for i in range(DRAWS)
    ]
    res = pool.map(work, jobs, chunksize=8)
    ordr, selr = res[:DRAWS], res[DRAWS:]
    f23 = {k: portfolio(k, 0, T23) for k in ("V2", "SELRISE")}
    jobs23 = [("ORDRAND", 9000 + i, T23) for i in range(DRAWS // 2)] + [
        ("SELRAND", 12000 + i, T23) for i in range(DRAWS // 2)
    ]
    res23 = pool.map(work, jobs23, chunksize=8)
ordr23, selr23 = res23[: DRAWS // 2], res23[DRAWS // 2 :]
ix = index_ret


def dist(runs, m):
    a = np.array([stats(r[m]) for r in runs])
    return a  # columns: cagr, dd, calmar


def beat(v, d):
    return (
        100 * np.mean(v[0] > d[:, 0]),
        100 * np.mean(v[2] > d[:, 2]),
        100 * np.mean(abs(v[1]) < abs(d[:, 1])),
    )


def block(title, fx, o_runs, s_runs, periods, extra=()):
    print(f"\n=== {title}")
    out = {}
    for p in periods:
        m = mask(p)
        ic, idd, ik = stats(ix[m])
        v = stats(fx["V2"][m])
        print(f"\n[{p}] index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}")
        print(f"  {'V2':<10} CAGR {100 * v[0]:6.1f}%  DD {100 * v[1]:6.1f}%  Calmar {v[2]:5.2f}")
        for k in extra:
            e = stats(fx[k][m])
            print(f"  {k:<10} CAGR {100 * e[0]:6.1f}%  DD {100 * e[1]:6.1f}%  Calmar {e[2]:5.2f}")
        for nm, runs in (("ORDRAND", o_runs), ("SELRAND", s_runs)):
            d = dist(runs, m)
            b = beat(v, d)
            q = lambda j, x: float(np.quantile(d[:, j], x))  # noqa: E731, B023
            print(
                f"  {nm:<10} CAGR med {100 * q(0, 0.5):5.1f}% [5-95: {100 * q(0, 0.05):.1f}..{100 * q(0, 0.95):.1f}]  DD med {100 * q(1, 0.5):6.1f}% [{100 * q(1, 0.05):.1f}..{100 * q(1, 0.95):.1f}]  Calmar med {q(2, 0.5):4.2f} [{q(2, 0.05):.2f}..{q(2, 0.95):.2f}]"
            )
            print(
                f"  {'':<10} V2 beats {b[0]:.0f}% on CAGR, {b[1]:.0f}% on Calmar, {b[2]:.0f}% on shallower drawdown"
            )
            out[(p, nm)] = (b, d)
    return out


r1 = block(
    "2020-2024 continuous run",
    fixed,
    ordr,
    selr,
    list(PERIODS),
    extra=("SELMOM", "SELSWING", "GATESWING"),
)
r2 = block(
    "2023-2024, flat start 2023-01-02 (the Rise-odds window)",
    f23,
    ordr23,
    selr23,
    ["2023", "2024"],
    extra=("SELRISE",),
)
full = r1[("2020-24", "ORDRAND")][0], r1[("2020-24", "SELRAND")][0]
print("\n=== READ (frozen rule)")
print(
    f"ORDER skill: {'YES' if full[0][0] >= 95 and full[0][1] >= 95 else 'NO'} [v2 beats {full[0][0]:.0f}% on CAGR, {full[0][1]:.0f}% on Calmar of random orderings]"
)
print(
    f"SELECTION skill: {'YES' if full[1][0] >= 95 and full[1][1] >= 95 else 'NO'} [v2 beats {full[1][0]:.0f}% on CAGR, {full[1][1]:.0f}% on Calmar of random selections]"
)
med = {
    p: float(np.median(r1[(p, "ORDRAND")][1][:, 2])) for p in ("2020-21", "2022", "2023", "2024")
}
ok = [p for p in med if stats(fixed["V2"][mask(p)])[2] > med[p]]
print(
    f"STABLE: {'YES' if len(ok) >= 3 else 'NO'} [v2 Calmar above the random-ordering median in {len(ok)} of 4 sub-periods: {', '.join(ok) or 'none'}]"
)
sel95 = float(np.quantile(r1[("2020-24", "SELRAND")][1][:, 2], 0.95))
v2c = stats(fixed["V2"][mask("2020-24")])[2]
for k in ("SELSWING",):
    kc = stats(fixed[k][mask("2020-24")])[2]
    print(
        f"{k} helps: {'YES' if kc > v2c and kc > sel95 else 'NO'} [Calmar {kc:.2f} vs v2 {v2c:.2f} vs random-selection 95th pct {sel95:.2f}]"
    )
k23 = stats(f23["SELRISE"][mask("2023") | mask("2024")])[2]
v23 = stats(f23["V2"][mask("2023") | mask("2024")])[2]
s23 = float(np.quantile(dist(selr23, mask("2023") | mask("2024"))[:, 2], 0.95))
print(
    f"SELRISE helps: {'YES' if k23 > v23 and k23 > s23 else 'NO'} [Calmar {k23:.2f} vs v2 {v23:.2f} vs random-selection 95th pct {s23:.2f}, 2023-24]"
)
