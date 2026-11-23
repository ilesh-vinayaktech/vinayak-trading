# ruff: noqa: E731, E741
# ruff: noqa: E501
"""Market-regime study (2026-11-20): do the hold-strong strategies lose less if they stay out (or get out) when the broad market is weak? RESEARCH ONLY.

Owner: per-stock sell and entry timing found nothing (study_early_sell, study_swing_start, study_weakening); the strategies fail in market-wide down years (2022, 2025).
Entries and the sell are the strategies' own (study_hold_strong rules: strong gate, 20-session cooldown, 3 closes under EMA50 or 4 ATR chandelier).
Regimes (3, fixed BEFORE the run; ON = healthy): R1 real NIFTY 500 close > its 200-day average; R2 NIFTY 500 close > its EMA50; R3 breadth: >= 50% of liquid stocks closed above their own 200-day average.
Modes: GATE = new entries only while the regime is ON (decided at the signal close); GATE+EXIT = also sell every holding once the regime has been OFF for 3 sessions in a row (filled next open).
PASS (a variant passes only if ALL hold vs the same strategy without a regime, 2020-24, Rs 10k orders, 0.48% round trip): Calmar above; max drawdown at least 5 points shallower;
the 2022 net return above; net CAGR at least 80% of the plain strategy's. Development years only (the 2025-26 holdout is never read). usage: study_regime.py [--db URL]"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg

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
    nifty = conn.execute(
        "SELECT trade_date, close::float8 FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 500' AND trade_date >= '2018-01-01' AND trade_date < %s ORDER BY trade_date",
        (END,),
    ).fetchall()
    print(describe(Costs(conn)))
d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
O, H, L, C, V = (
    d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
)  # noqa: E741
T, S = C.shape
idx = pd.DatetimeIndex(C.index)
YEAR = np.asarray(idx.year)
N, CD, FIRST = 10, 20, 2020
COST = flat_cost()
n500 = pd.Series(dict(nifty))
n500.index = pd.DatetimeIndex(n500.index)
nx = n500.reindex(n500.index.union(idx)).ffill()  # the index on the panel's sessions
r1 = (nx > nx.rolling(200).mean()).reindex(idx)
r2 = (nx > nx.ewm(span=50, adjust=False).mean()).reindex(idx)
liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
base = liq & (C.notna().cumsum() >= 252)
r3 = (C > C.rolling(200).mean()).where(liq).mean(axis=1) >= 0.50
REGIME = {
    "R1 N500 > 200d avg": r1.to_numpy(bool),
    "R2 N500 > EMA50": r2.to_numpy(bool),
    "R3 breadth >= 50% over own 200d": r3.to_numpy(bool),
}
pc = C.shift(1)
ema50 = C.ewm(span=50, adjust=False).mean()
tr = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
top = H.rolling(22).max()
up = (C > ema50) & (ema50 > ema50.shift(10) * 1.005)
rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
strong = up & (C >= 0.90 * C.rolling(252).max()) & (rs >= 0.80)
delta = C.diff()
up_, dn_ = delta.clip(lower=0), (-delta.clip(upper=0))
rsi5 = 100 - 100 / (
    1
    + up_.ewm(alpha=1 / 5, adjust=False).mean()
    / dn_.ewm(alpha=1 / 5, adjust=False).mean().replace(0, np.nan)
)
ENTRY = {
    "ride": (C > pc.rolling(20).max()) & up,
    "pullback": (C > C.rolling(200).mean()) & (rsi5 < 30),
}
BASE = ((C < ema50).rolling(3).sum() == 3) | (C <= top - 4 * atr)
cool = BASE.rolling(CD, min_periods=1).max().astype(bool)
o, c = O.to_numpy(float), C.to_numpy(float)
n500_ret = nx.pct_change().reindex(idx).fillna(0).to_numpy()


def portfolio(sig, out, order, cost):
    ret, held, sell, buy = np.zeros(T), set(), set(), []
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
        ret[t] = r / N
        sell = {s for s in held if out[t, s]}
        cand = np.flatnonzero(sig[t])
        cand = [int(s) for s in cand[np.argsort(order[t, cand], kind="stable")] if s not in held]
        buy = [s for s in cand if t + 1 < T and np.isfinite(o[t + 1, s])][
            : max(N - (len(held) - len(sell)), 0)
        ]
    return ret


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


keep = YEAR >= FIRST
nc_, nd_, nk_ = stats(n500_ret[keep])
print(
    f"panel {T} x {S} (to {idx[-1].date()}, holdout unread); cost {100 * COST:.2f}%; NIFTY 500 buy-and-hold CAGR {100 * nc_:.1f}% DD {100 * nd_:.1f}% Calmar {nk_:.2f}"
)
for nme, on in REGIME.items():
    print(
        f"  {nme}: ON {100 * on[keep].mean():.0f}% of sessions; by year "
        + " ".join(f"{y}:{100 * on[YEAR == y].mean():.0f}%" for y in range(2020, 2025))
    )
order = -np.nan_to_num(rs.to_numpy(float), nan=-1.0)
BASE_NP = BASE.to_numpy()
for fam, ent in ENTRY.items():
    sig0 = (ent & base & strong & ~cool).to_numpy()
    print(f"\n== {fam} (2020-24) ==")
    print(
        f"{'variant':<46}{'trades':>7}{'netCAGR':>8}{'DD':>7}{'Calmar':>7}  net by year 2020-24         VERDICT"
    )
    ref = None
    variants = [("no regime (current)", None, False)] + [
        (f"{n} / {m}", on, m == "GATE+EXIT")
        for n, on in REGIME.items()
        for m in ("GATE", "GATE+EXIT")
    ]
    for name, on, exit_too in variants:
        sig, out = sig0, BASE_NP
        if on is not None:
            sig = sig0 & on[:, None]
            if exit_too:
                off3 = pd.Series(~on).rolling(3).sum().to_numpy() == 3
                out = BASE_NP | off3[:, None]
        n = portfolio(sig, out, order, COST)
        nc, nd, nk = stats(n[keep])
        yrs = [np.prod(1 + n[YEAR == y]) - 1 for y in range(2020, 2025)]
        if ref is None:
            ref, verdict = (nc, nd, nk, yrs), ""
        else:
            verdict = (
                "PASS"
                if nk > ref[2]
                and abs(nd) <= abs(ref[1]) - 0.05
                and yrs[2] > ref[3][2]
                and nc >= 0.8 * ref[0]
                else "FAIL"
            )
        print(
            f"{name:<46}{int((sig & keep[:, None]).sum()):>7}{100 * nc:>8.1f}{100 * nd:>7.1f}{nk:>7.2f}  "
            + " ".join(f"{100 * y:+5.0f}" for y in yrs)
            + f"   {verdict}"
        )
