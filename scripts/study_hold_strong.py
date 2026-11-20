# ruff: noqa: E501
"""Hold-strong study (2026-11-20): buy only strong stocks, hold until a strong sell signal, never churn. RESEARCH ONLY.

Owner idea: the strategies are positive before cost but trade too often, so cost eats them. Test that directly: for each entry family
(breakout = trend_ride, ema_macd = ema_macd_cross, pullback = trend_pullback) compare the OLD behaviour (loose entry, quick exit)
with the NEW behaviour (STRONG gate on entry, PATIENT exit, cooldown after an exit), each shown GROSS (no cost) and NET (real round trip).
Not touched: scripts/study_fresh_technical.py. Data: Kite adjusted bars before the holdout (config/research_holdout.json); liquid stocks only.

STRONG gate (signal at close T, buy open T+1): UP state (close > EMA50, EMA50 up >= 0.5% in 10 sessions) AND close within 10% of its 252-session high
AND 126-session return in the top 20% of liquid stocks. PATIENT exit (decided at a close, sold next open): close under EMA50 for 3 sessions in a row, or close at/under the
chandelier stop (22-session high - 4 ATR14). COOLDOWN (stateless, like the strategies): no entry while a patient-exit signal fired in the last STUDY_COOLDOWN sessions (default 20; 0 = only today's signal).
Candidates are ranked strongest first (126-session return) for NEW; OLD keeps each strategy's own order (breakout: tightest stop; others: lowest instrument).
Portfolio: max N slots (N = STUDY_SLOTS, default 10), equal weight, cost charged at entry (whole round trip), idle slots earn 0. Cost per trade is the DB schedule at STUDY_ORDER_VALUE.
Frozen before the run. PASS for a NEW variant needs: net portfolio Calmar above the OLD version of the same family AND above the equal-weight index, net CAGR above the OLD, positive net in >= 4 of 5 years 2020-2024.
usage: study_hold_strong.py [--db URL]"""

import argparse
import json
import os
import sys
from datetime import date, timedelta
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
    Path(
        os.environ.get("STUDY_LOCK_FILE")
        or Path(__file__).resolve().parents[1] / "config/research_holdout.json"
    ).read_text()
)  # STUDY_LOCK_FILE: a dry run of the holdout code path on a window that is not the holdout
HOLDOUT = (
    os.environ.get("STUDY_HOLDOUT") == "1"
)  # read the holdout window too and judge on it: only run_holdout_hold_strong_v1.py sets this, once
END = (
    (date.fromisoformat(LOCK["holdout_end"]) + timedelta(days=1))
    if HOLDOUT
    else LOCK["holdout_start"]
)
FIRST = date.fromisoformat(LOCK["holdout_start"]).year if HOLDOUT else 2020  # first year judged
YEARS = (
    range(FIRST, date.fromisoformat(LOCK["holdout_end"]).year + 1) if HOLDOUT else range(2020, 2025)
)
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
    print(describe(Costs(conn)))
d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
O, H, L, C, V = (  # noqa: E741
    d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
)
T, S = C.shape
idx = pd.DatetimeIndex(C.index)
N = int(os.environ.get("STUDY_SLOTS", "10"))
CD = int(
    os.environ.get("STUDY_COOLDOWN", "20")
)  # sessions a patient-exit signal blocks buying the stock again
liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
ready = C.notna().cumsum() >= 252
ema50 = C.ewm(span=50, adjust=False).mean()
pc = C.shift(1)
tr = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
top = H.rolling(22).max()
up = (C > ema50) & (ema50 > ema50.shift(10) * 1.005)
rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
NEAR = float(
    os.environ.get("STUDY_NEAR", "0.90")
)  # share of the 252-session high the close must be at or above (0 = no such test)
strong = up & (C >= NEAR * C.rolling(252).max()) & (rs >= 0.80)
index_ret = C.pct_change().where(liq).mean(axis=1).fillna(0).to_numpy()
o, c = O.to_numpy(float), C.to_numpy(float)
base = liq & ready

# entry families
e9, e21 = (C.ewm(span=s, adjust=False).mean() for s in (9, 21))
macd = C.ewm(span=12, adjust=False).mean() - C.ewm(span=26, adjust=False).mean()
msig = macd.ewm(span=9, adjust=False).mean()
ue, um = e9 > e21, macd > msig
fresh = lambda u: (u & ~u.shift(1, fill_value=False)).rolling(3).max().astype(bool)  # noqa: E731
delta = C.diff()
gain, loss = (
    delta.clip(lower=0).ewm(alpha=1 / 5, adjust=False).mean(),
    (-delta.clip(upper=0)).ewm(alpha=1 / 5, adjust=False).mean(),
)
rsi5 = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
FAMILY = {
    "breakout": (C > pc.rolling(20).max()) & up & (C > top - 3 * atr),
    "ema_macd": ue & um & fresh(ue) & fresh(um),
    "pullback": (C > C.rolling(200).mean()) & (rsi5 < 30),
}
OLD_EXIT = {
    "breakout": (C <= top - 3 * atr) | (C < ema50),
    "ema_macd": ~(ue & um),
    "pullback": (C <= C.rolling(200).mean()) | (rsi5 > 50),
}
if HOLDOUT:  # only the two frozen strategies are judged on the holdout
    FAMILY.pop("ema_macd")
PATIENT_DF = ((C < ema50).rolling(3).sum() == 3) | (C <= top - 4 * atr)
PATIENT = PATIENT_DF.to_numpy()
COOL = PATIENT_DF.rolling(max(CD, 1), min_periods=1).max().astype(bool)
RS = rs.to_numpy(float)
PCTHI = (C / C.rolling(252).max()).to_numpy(float)  # close as a share of its 252-session high
RISK = ((C - (top - 3 * atr)) / C).to_numpy(float)
NAMED = {"breakout": RISK}
COST = flat_cost()


def build(family: str, new: bool):
    entry = (
        (C > pc.rolling(20).max()) & up if new and family == "breakout" else FAMILY[family]
    )  # NEW breakout needs no stop test: the cooldown already blocks a name at its stop
    sig = (entry & base & (strong & ~COOL if new else True)).to_numpy()
    out = PATIENT if new else OLD_EXIT[family].to_numpy()
    order = (
        -np.nan_to_num(RS, nan=-1.0)
        if new
        else NAMED.get(family, np.tile(np.arange(S, dtype=float), (T, 1)))
    )
    return sig, out, order, 0


def trades(sig, out, cd) -> pd.DataFrame:
    rec = []
    for s in range(S):
        ex_all = np.flatnonzero(out[:, s])
        t = 0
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
                rec.append((t, s, x, o[x, s] / o[e, s] - 1, x - e))
            t = x + cd
    return pd.DataFrame(rec, columns=["t", "s", "x", "ret", "days"])


def portfolio(sig, out, order, cd, cost):
    ret, invested = np.zeros(T), np.zeros(T)
    held, sell, buy, block = set(), set(), [], np.zeros(S, int)
    for t in range(1, T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        for s in sell:
            block[s] = t + cd
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - cost
            held.add(s)
        ret[t], invested[t] = r / N, len(held) / N
        sell = {s for s in held if out[t, s]}
        cand = np.flatnonzero(sig[t] & (block <= t))
        cand = [int(s) for s in cand[np.argsort(order[t, cand], kind="stable")] if s not in held]
        free = N - (len(held) - len(sell))
        buy = [s for s in cand if t + 1 < T and np.isfinite(o[t + 1, s])][: max(free, 0)]
    return ret, invested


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
print(
    f"{'family':<9}{'rule':<5}{'trades':>7}{'%hi@buy':>8}{'days':>6}{'win%':>6}{'grossmean%':>11}{'netmean%':>9}{'cost drag/yr%':>14}{'grossCAGR':>10}{'netCAGR':>8}{'DD':>7}{'Calmar':>7}{'inv%':>5}  net by year 2020-24"
)
res = {}
for fam in FAMILY:
    for new in (False, True):
        sig, out, order, cd = build(fam, new)
        tdf = trades(sig, out, cd)
        tdf["year"] = idx[tdf.t.to_numpy()].year
        tdf = tdf[tdf.year >= FIRST]
        g, inv = portfolio(sig, out, order, cd, 0.0)
        n, _ = portfolio(sig, out, order, cd, COST)
        gc = stats(g[keep])[0]
        nc, nd, nk = stats(n[keep])
        yrs = [np.prod(1 + n[np.asarray(idx.year == y)]) - 1 for y in YEARS]
        res[(fam, new)] = (nk, nc, sum(y > 0 for y in yrs))
        print(
            f"{fam:<9}{'NEW' if new else 'old':<5}{len(tdf):>7}{100 * np.nanmean(PCTHI[tdf.t.to_numpy(), tdf.s.to_numpy()]):>8.1f}{tdf.days.mean():>6.1f}{100 * (tdf.ret > 0).mean():>6.1f}{100 * tdf.ret.mean():>11.2f}{100 * (tdf.ret.mean() - COST):>9.2f}"
            f"{100 * (gc - nc):>14.1f}{100 * gc:>10.1f}{100 * nc:>8.1f}{100 * nd:>7.1f}{nk:>7.2f}{100 * inv[keep].mean():>5.0f}  "
            + " ".join(f"{100 * y:+.0f}" for y in yrs)
        )
print()
for fam in () if HOLDOUT else FAMILY:  # the development verdict is not the holdout rule
    (ok, oc, _), (nk, nc, py) = res[(fam, False)], res[(fam, True)]
    print(
        f"VERDICT {fam}: {'PASS' if nk > ok and nk > ik and nc > oc and py >= 4 else 'FAIL'}  [NEW Calmar {nk:.2f} vs old {ok:.2f} vs index {ik:.2f}; net CAGR {100 * nc:.1f}% vs old {100 * oc:.1f}%; positive years {py}/5]"
    )

if HOLDOUT:
    # the success rule fixed in frozen_HOLD_STRONG_V1.json before this run: net CAGR above zero AND above the index's AND a shallower max drawdown than the index's
    for fam in FAMILY:
        sig, out, order, cd = build(fam, True)
        n, _ = portfolio(sig, out, order, cd, COST)
        nc, nd, _ = stats(n[keep])
        ok = nc > 0 and nc > ic and abs(nd) < abs(idd)
        print(
            f"HOLDOUT {fam}: {'PASS' if ok else 'FAIL'}  [net CAGR {100 * nc:.1f}% vs index {100 * ic:.1f}% (above 0 and above index: {nc > 0 and nc > ic}); max DD {100 * nd:.1f}% vs index {100 * idd:.1f}% (shallower: {abs(nd) < abs(idd)})]"
        )
