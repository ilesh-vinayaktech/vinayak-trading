# ruff: noqa: E731, E741
# ruff: noqa: E501
"""Weakening-score study (2026-11-20): sell a held strong stock when a score learned from HISTORY says it is weakening. RESEARCH ONLY.

Owner: the buy is a strong signal; the only thing needed is to sell when the stock is weakening. Single fixed rules (tighter stops, EMA/MACD crosses) all lost to the
current sell (scripts/study_early_sell.py); this tests ONE score that combines many weakness signs, learned only from earlier years.
Entries are the strategies' own (ride breakout-20, pullback sma200 + RSI5 < 30, both behind the strong gate + 20-session cooldown). Rows = every session a stock is held under the
CURRENT sell (3 closes under EMA50 or 4 ATR chandelier). Label WEAK = the close 20 sessions later is below today's close (holding from here loses).
Features (ATR-normalised, no look-ahead): drop from 22d high; close vs EMA10/20/50; EMA20/EMA50 slope; MACD histogram and its 3d change; RSI14; 126d return rank and its 10d change;
5d/50d volume ratio; share of the last 10 sessions' volume on down days; mean close position in the day's range (5d); sessions since the 22d high; run-up from the 60d low; market 20d return.
Model: logistic regression (standardised, balanced). WALK-FORWARD: for test year Y in 2022, 2023, 2024 it trains on rows dated before 1 Nov of Y-1 (a gap longer than the 20-session label) and scores year Y only.
Sell rule tested = current sell OR score >= THR; THR in {0.60, 0.70, 0.80} (all three reported; fixed BEFORE the run, no tuning). Portfolio: 10 slots, Rs 10k orders (0.48% round trip), cooldown follows the sell.
PASS (per strategy, a THR passes only if ALL hold, on 2022-24 combined, against the current sell on the same days): net CAGR above, max drawdown no deeper, Calmar above,
and the year's net return at least the current sell's in >= 2 of the 3 years. Development years only (the 2025-26 holdout is never read). usage: study_weakening.py [--db URL]"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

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
N, CD, HORIZON = 10, 20, 20
COST = flat_cost()
liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
base = liq & (C.notna().cumsum() >= 252)
pc = C.shift(1)
ema = {n: C.ewm(span=n, adjust=False).mean() for n in (10, 20, 50)}
tr = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
top = H.rolling(22).max()
up = (C > ema[50]) & (ema[50] > ema[50].shift(10) * 1.005)
rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
strong = up & (C >= 0.90 * C.rolling(252).max()) & (rs >= 0.80)
index_ret = C.pct_change().where(liq).mean(axis=1).fillna(0)
macd = C.ewm(span=12, adjust=False).mean() - C.ewm(span=26, adjust=False).mean()
hist = macd - macd.ewm(span=9, adjust=False).mean()
delta = C.diff()
up_, dn_ = delta.clip(lower=0), (-delta.clip(upper=0))
rsi14 = 100 - 100 / (
    1
    + up_.ewm(alpha=1 / 14, adjust=False).mean()
    / dn_.ewm(alpha=1 / 14, adjust=False).mean().replace(0, np.nan)
)
rsi5 = 100 - 100 / (
    1
    + up_.ewm(alpha=1 / 5, adjust=False).mean()
    / dn_.ewm(alpha=1 / 5, adjust=False).mean().replace(0, np.nan)
)
ENTRY = {
    "ride": (C > pc.rolling(20).max()) & up,
    "pullback": (C > C.rolling(200).mean()) & (rsi5 < 30),
}
below = lambda e, k: (C < e).rolling(k).sum() == k  # noqa: E731
BASE = below(ema[50], 3) | (C <= top - 4 * atr)

days_since_high = H.rolling(22).apply(lambda x: len(x) - 1 - np.nanargmax(x), raw=True)
rng = (H - L).replace(0, np.nan)
FEATURES = {
    "drop_from_high_atr": (top - C) / atr,
    "vs_ema10_atr": (C - ema[10]) / atr,
    "vs_ema20_atr": (C - ema[20]) / atr,
    "vs_ema50_atr": (C - ema[50]) / atr,
    "ema20_slope_atr": (ema[20] - ema[20].shift(5)) / atr,
    "ema50_slope_atr": (ema[50] - ema[50].shift(10)) / atr,
    "macd_hist_atr": hist / atr,
    "macd_hist_chg3": (hist - hist.shift(3)) / atr,
    "rsi14": rsi14,
    "rs_rank": rs,
    "rs_chg10": rs - rs.shift(10),
    "vol_5_50": V.rolling(5).mean() / V.rolling(50).mean(),
    "down_vol_share": (V.where(C < pc, 0)).rolling(10).sum() / V.rolling(10).sum(),
    "close_pos_5d": ((C - L) / rng).rolling(5).mean(),
    "days_since_high": days_since_high,
    "runup_60d_low": C / L.rolling(60).min() - 1,
}
NAMES = [*FEATURES, "mkt20"]
mkt = np.tile(
    index_ret.rolling(20).sum().to_numpy()[:, None], (1, S)
)  # market 20d return, same for every stock
X = np.stack([f.to_numpy(float) for f in FEATURES.values()] + [mkt], axis=2)  # (T, S, F)
o, c = O.to_numpy(float), C.to_numpy(float)
fwd = np.full((T, S), np.nan)
fwd[:-HORIZON] = c[HORIZON:] / c[:-HORIZON] - 1
WEAK = fwd < 0


def held_days(sig, out):
    """(T,S) bool: sessions a stock is held after a signal (buy the next open, until the exit signal). Mirrors study_early_sell.trades."""
    m = np.zeros((T, S), dtype=bool)
    for s in range(S):
        ex_all, t = np.flatnonzero(out[:, s]), 0
        while t < T - 2:
            if not sig[t, s]:
                t += 1
                continue
            e = t + 1
            nxt = ex_all[(ex_all >= e) & (ex_all < T - 1)]
            if nxt.size == 0 or not np.isfinite(o[e, s]):
                break
            x = int(nxt[0])
            m[e:x, s] = (
                True  # held through the session before the exit signal (the sell fills at the next open)
            )
            t = x + 1
    return m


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


# training rows: every held session under the CURRENT sell, for both strategies' entries
rows_mask = np.zeros((T, S), dtype=bool)
cool0 = BASE.rolling(CD, min_periods=1).max().astype(bool)
for ent in ENTRY.values():
    rows_mask |= held_days((ent & base & strong & ~cool0).to_numpy(), BASE.to_numpy())
ok_row = ~np.isnan(X).any(axis=2)
rows_mask &= ok_row & ~np.isnan(fwd)
print(
    f"panel {T} x {S} (to {idx[-1].date()}, holdout unread); training-pool rows {rows_mask.sum()}; WEAK share {100 * WEAK[rows_mask].mean():.1f}%; cost {100 * COST:.2f}%"
)

score = np.full((T, S), np.nan)  # out-of-sample score, only for the test years
for ty in (2022, 2023, 2024):
    cut = int(np.searchsorted(idx.to_numpy(), np.datetime64(f"{ty - 1}-11-01")))
    tr_m = rows_mask & (np.arange(T)[:, None] < cut)
    te_m = ok_row & (YEAR == ty)[:, None]
    sc = StandardScaler().fit(X[tr_m])
    lr = LogisticRegression(class_weight="balanced", max_iter=500).fit(
        sc.transform(X[tr_m]), WEAK[tr_m]
    )
    score[te_m] = lr.predict_proba(sc.transform(X[te_m]))[:, 1]
    held_te = rows_mask & (YEAR == ty)[:, None]
    top4 = sorted(zip(NAMES, lr.coef_[0], strict=True), key=lambda z: -abs(z[1]))[:4]
    print(
        f"test {ty}: train rows {int(tr_m.sum())}, held test rows {int(held_te.sum())}, AUC (holding loses over 20 sessions) {roc_auc_score(WEAK[held_te], score[held_te]):.3f}; top coefficients "
        + ", ".join(f"{n}{c_:+.2f}" for n, c_ in top4)
    )

test = (YEAR >= 2022) & (YEAR <= 2024)
order = -np.nan_to_num(rs.to_numpy(float), nan=-1.0)
for fam, ent in ENTRY.items():
    print(f"\n== {fam} (2022-24, walk-forward) ==")
    print(
        f"{'sell rule':<22}{'trades':>7}{'netCAGR':>8}{'DD':>7}{'Calmar':>7}  net by year 2022 2023 2024   VERDICT"
    )
    ref = None
    for name, thr in (
        ("current sell", None),
        ("sell | score>=0.60", 0.60),
        ("sell | score>=0.70", 0.70),
        ("sell | score>=0.80", 0.80),
    ):
        out = BASE.to_numpy() | ((np.nan_to_num(score, nan=0.0) >= thr) if thr else False)
        cool = (
            pd.DataFrame(out, index=C.index, columns=C.columns)
            .rolling(CD, min_periods=1)
            .max()
            .astype(bool)
        )
        sig = (ent & base & strong & ~cool).to_numpy()
        n = portfolio(sig, out, order, COST)
        nc, nd, nk = stats(n[test])
        yrs = [np.prod(1 + n[YEAR == y]) - 1 for y in (2022, 2023, 2024)]
        if ref is None:
            ref, verdict = (nc, nd, nk, yrs), ""
        else:
            verdict = (
                "PASS"
                if nc > ref[0]
                and abs(nd) <= abs(ref[1])
                and nk > ref[2]
                and sum(y >= r for y, r in zip(yrs, ref[3], strict=True)) >= 2
                else "FAIL"
            )
        print(
            f"{name:<22}{int((sig & test[:, None]).sum()):>7}{100 * nc:>8.1f}{100 * nd:>7.1f}{nk:>7.2f}  "
            + " ".join(f"{100 * y:+6.0f}" for y in yrs)
            + f"   {verdict}"
        )
