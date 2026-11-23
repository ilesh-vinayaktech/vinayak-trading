# ruff: noqa: E731, E741
# ruff: noqa: E501
"""Early-sell study (2026-11-20): can the hold-strong strategies (trend_ride, trend_pullback) sell earlier without cutting the winners? RESEARCH ONLY.

Same entries as the strategies today (STRONG gate + cooldown, scripts/study_hold_strong.py); only the SELL rule changes. Every rule is stateless
(computed from the bars), decided at a close and filled at the next open. Cooldown follows the sell rule being tested.
Development years 2020-24 ONLY (the 2025-26 holdout is never read). Cost per trade is the DB schedule at STUDY_ORDER_VALUE (default Rs 10,000: Rs 1 lakh / 10 slots).
giveback = mean share of the trade's peak high given back by the sell fill (lower = sells nearer the top).
usage: study_early_sell.py [--db URL]"""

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
    print(describe(Costs(conn)))
d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
O, H, L, C, V = (
    d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
)  # noqa: E741
T, S = C.shape
idx = pd.DatetimeIndex(C.index)
N, CD, FIRST = 10, 20, 2020
liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
ready = C.notna().cumsum() >= 252
ema = {n: C.ewm(span=n, adjust=False).mean() for n in (10, 20, 50)}
pc = C.shift(1)
tr = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
top = H.rolling(22).max()
up = (C > ema[50]) & (ema[50] > ema[50].shift(10) * 1.005)
rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
strong = up & (C >= 0.90 * C.rolling(252).max()) & (rs >= 0.80)
index_ret = C.pct_change().where(liq).mean(axis=1).fillna(0).to_numpy()
o, c, h = O.to_numpy(float), C.to_numpy(float), H.to_numpy(float)
base = liq & ready
macd = C.ewm(span=12, adjust=False).mean() - C.ewm(span=26, adjust=False).mean()
msig = macd.ewm(span=9, adjust=False).mean()
delta = C.diff()
gain, loss = (
    delta.clip(lower=0).ewm(alpha=1 / 5, adjust=False).mean(),
    (-delta.clip(upper=0)).ewm(alpha=1 / 5, adjust=False).mean(),
)
rsi5 = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
ENTRY = {  # same entry rules as the strategies (trend_ride breakout 20; trend_pullback sma200 + rsi5 < 30)
    "ride": (C > pc.rolling(20).max()) & up,
    "pullback": (C > C.rolling(200).mean()) & (rsi5 < 30),
}
below = lambda e, k: (C < e).rolling(k).sum() == k  # noqa: E731  closes under `e` k sessions in a row
chand = lambda m: C <= top - m * atr  # noqa: E731
ext = (top - ema[50]) / atr  # how far (in ATR) the 22-session high had run above EMA50
adapt = lambda hi, lo: (
    C
    <= top
    - pd.DataFrame(
        np.where(ext > hi, 2.5 if lo == 2.5 else 2.0, 4.0), index=C.index, columns=C.columns
    )
    * atr
)  # noqa: E731
below_x = lambda a, b, k: (a < b).rolling(k).sum() == k  # noqa: E731  `a` under `b` k sessions in a row
BASE = below(ema[50], 3) | chand(4)
SELL = {
    "base (3xEMA50|4ATR)": BASE,
    "chandelier 3 ATR": below(ema[50], 3) | chand(3),
    "chandelier 2.5 ATR": below(ema[50], 3) | chand(2.5),
    "2xEMA50|4ATR": below(ema[50], 2) | chand(4),
    "1xEMA50|4ATR": below(ema[50], 1) | chand(4),
    "2xEMA20|4ATR": below(ema[20], 2) | chand(4),
    "3xEMA20|4ATR": below(ema[20], 3) | chand(4),
    "EMA20&MACD<sig|4ATR": ((C < ema[20]) & (macd < msig)) | BASE,
    "MACD<signal alone": macd < msig,
    "MACD<signal|base": (macd < msig) | BASE,
    "MACD<signal 2 days|base": below_x(macd, msig, 2) | BASE,
    "MACD<0 alone": macd < 0,
    "close<10d low|base": (C < L.shift(1).rolling(10).min()) | BASE,
    "close<20d low|base": (C < L.shift(1).rolling(20).min()) | BASE,
    "RS<50%|base": (rs < 0.5) | BASE,
    "adaptive chand 4->2.5 if ext>6": below(ema[50], 3) | adapt(6, 2.5),
    "adaptive chand 4->2 if ext>8": below(ema[50], 3) | adapt(8, 2.0),
}
RS_, COST = rs.to_numpy(float), flat_cost()


def trades(sig, out):
    rec = []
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
            x = int(nxt[0]) + 1
            if np.isfinite(o[x, s]):
                pk = np.nanmax(h[e : x + 1, s])
                rec.append((t, o[x, s] / o[e, s] - 1, x - e, 1 - o[x, s] / pk))
            t = x
    return pd.DataFrame(rec, columns=["t", "ret", "days", "giveback"])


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


keep = np.asarray(idx.year >= FIRST)
ic, idd, ik = stats(index_ret[keep])
print(
    f"panel {T} sessions x {S} stocks (to {idx[-1].date()}, holdout unread); slots {N}; cost {100 * COST:.2f}%/round trip; index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
)
for fam, ent in ENTRY.items():
    print(f"\n== {fam} ==")
    print(
        f"{'sell rule':<32}{'trades':>7}{'days':>6}{'win%':>6}{'netmean%':>9}{'giveback%':>10}{'netCAGR':>8}{'DD':>7}{'Calmar':>7}  net by year 2020-24"
    )
    for name, sell in SELL.items():
        cool = sell.rolling(CD, min_periods=1).max().astype(bool)
        sig = (ent & base & strong & ~cool).to_numpy()
        out, order = sell.to_numpy(), -np.nan_to_num(RS_, nan=-1.0)
        tdf = trades(sig, out)
        tdf = tdf[np.asarray(idx.year)[tdf.t.to_numpy()] >= FIRST]
        n = portfolio(sig, out, order, COST)
        nc, nd, nk = stats(n[keep])
        yrs = [np.prod(1 + n[np.asarray(idx.year == y)]) - 1 for y in range(2020, 2025)]
        print(
            f"{name:<32}{len(tdf):>7}{tdf.days.mean():>6.1f}{100 * (tdf.ret > 0).mean():>6.1f}{100 * (tdf.ret.mean() - COST):>9.2f}{100 * tdf.giveback.mean():>10.1f}{100 * nc:>8.1f}{100 * nd:>7.1f}{nk:>7.2f}  "
            + " ".join(f"{100 * y:+.0f}" for y in yrs)
        )
