# ruff: noqa: E501, E741
"""Trend ride v2: WHEN does it work and when does it fail? (2026-11-21, owner review "Experiment 2"). RESEARCH ONLY, development data only (Kite bars before the holdout start). DESCRIPTIVE: it adds no filter.

v2 exactly as in study_hold_strong.py (NEW breakout), N slots (10 and 20 both run), equal weight, DB cost, flat start 2020-01-01. Its daily net return on day t is grouped by the market state known at the CLOSE of day t-1 (lagged one session: no look-ahead):
  S1 Nifty 50 above / below its 200-day average (`index_bar_1d`, NSE NIFTY 50).
  S2 market trend: BULL / SIDEWAYS / BEAR (`market_regime_daily.trend`), and trending (BULL or BEAR) vs SIDEWAYS.
  S3 breadth: share of stocks above their own 200-day average (`above200 / n200`): >= 60%, 40-60%, < 40%.
  S4 volatility regime: CALM / NORMAL / STRESSED (`market_regime_daily.volatility`: India VIX rank in its year, or VIX >= 25).
Per bucket: days, v2 annualised mean daily net return (x252), the same for the equal-weight liquid index, the excess, and the share of positive days. For each two-way contrast (above vs below 200 DMA; trending vs sideways; breadth >= 50 vs < 50; STRESSED vs not) the
difference in v2's annualised mean return and in its EXCESS over the index, with a 90% interval from a block bootstrap (20-day blocks, 2000 resamples, seed 7).
Frozen read: a relationship EXISTS only if the 90% interval of a contrast excludes 0 at BOTH 10 and 20 slots; otherwise no evidence. 8 contrasts are looked at, so one interval excluding 0 by chance is expected about once in 12 looks.
usage: study_trend_ride_conditions.py [--db URL]"""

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
    nifty = conn.execute(
        "SELECT trade_date, close::float8 FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 50' AND trade_date >= '2017-10-01' AND trade_date < %s ORDER BY trade_date",
        (END,),
    ).fetchall()
    mr = conn.execute(
        "SELECT day, trend, volatility, above200, n200 FROM market_regime_daily WHERE day < %s",
        (END,),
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


ELIG = SIG  # v2's own candidate mask
ORDER0 = ORDERS["R0"]


def portfolio(n, t0):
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
        ret[t] = r / n
        sell = {s for s in held if OUT[t, s]}
        cand = np.flatnonzero(SIG[t] & (block <= t))
        cand = cand[np.argsort(ORDER0[t, cand], kind="stable")]
        free = n - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret


# ---- market states, lagged one session
nf = pd.Series({pd.Timestamp(d): c_ for d, c_ in nifty}).sort_index()
above = (
    ((nf > nf.rolling(200).mean()) & nf.rolling(200).mean().notna())
    .astype(float)
    .where(nf.rolling(200).mean().notna())
)
mrd = (
    pd.DataFrame(mr, columns=["day", "trend", "vol", "a200", "n200"])
    .assign(day=lambda d: pd.to_datetime(d["day"]))
    .set_index("day")
    .sort_index()
)
mrd["breadth"] = 100 * mrd["a200"].astype(float) / mrd["n200"].astype(float)
st = pd.DataFrame(index=idx)
st["above"] = above.reindex(idx, method="ffill").shift(1)
st["trend"] = mrd["trend"].reindex(idx).shift(1)
st["vol"] = mrd["vol"].reindex(idx).shift(1)
st["breadth"] = mrd["breadth"].reindex(idx).shift(1)
YR = np.asarray(idx.year)
K = YR >= 2020
ix = index_ret
BUCKETS = {
    "S1 Nifty vs 200 DMA": {"above": st["above"] == 1.0, "below": st["above"] == 0.0},
    "S2 market trend": {
        "BULL": st["trend"] == "BULL",
        "SIDEWAYS": st["trend"] == "SIDEWAYS",
        "BEAR": st["trend"] == "BEAR",
    },
    "S3 breadth (above 200 DMA)": {
        ">=60%": st["breadth"] >= 60,
        "40-60%": (st["breadth"] >= 40) & (st["breadth"] < 60),
        "<40%": st["breadth"] < 40,
    },
    "S4 volatility": {
        "CALM": st["vol"] == "CALM",
        "NORMAL": st["vol"] == "NORMAL",
        "STRESSED": st["vol"] == "STRESSED",
    },
}
CONTRASTS = {
    "Nifty above vs below 200 DMA": (st["above"] == 1.0, st["above"] == 0.0),
    "trending (BULL/BEAR) vs SIDEWAYS": (
        st["trend"].isin(["BULL", "BEAR"]),
        st["trend"] == "SIDEWAYS",
    ),
    "breadth >= 50% vs < 50%": (st["breadth"] >= 50, st["breadth"] < 50),
    "STRESSED vs not": (st["vol"] != "STRESSED", st["vol"] == "STRESSED"),
}
rng = np.random.default_rng(7)


def boot(x, ma, mb, nres=2000, blk=20):
    """90% interval of 252 * (mean on days in A - mean on days in B) with a block bootstrap over the whole day sequence."""
    n = len(x)
    out = np.empty(nres)
    nb = -(-n // blk)
    for i in range(nres):
        ids = (rng.integers(0, n - blk + 1, nb)[:, None] + np.arange(blk)).ravel()[:n]
        xa, aa, bb = x[ids], ma[ids], mb[ids]
        out[i] = 252 * (xa[aa].mean() - xa[bb].mean()) if aa.any() and bb.any() else np.nan
    lo, hi = np.nanquantile(out, [0.05, 0.95])
    return float(lo), float(hi)


T20 = int(np.argmax(YR >= 2020))
verdict = {k: [] for k in CONTRASTS}
for n in (10, 20):
    r = portfolio(n, T20)
    ex = r - ix
    print(
        f"\n######## {n} slots: v2 net CAGR {100 * (np.prod(1 + r[K]) ** (252 / K.sum()) - 1):.1f}%, index {100 * (np.prod(1 + ix[K]) ** (252 / K.sum()) - 1):.1f}%"
    )
    for name, bk in BUCKETS.items():
        print(f"\n{name}")
        print(
            f"  {'bucket':<10}{'days':>6}{'v2 %/yr':>10}{'index %/yr':>12}{'excess':>9}{'up days':>9}"
        )
        for b, m in bk.items():
            mm = (m & K).to_numpy()
            if mm.sum() < 20:
                print(f"  {b:<10}{int(mm.sum()):>6}  too few days")
                continue
            print(
                f"  {b:<10}{int(mm.sum()):>6}{100 * 252 * r[mm].mean():>9.1f}%{100 * 252 * ix[mm].mean():>11.1f}%{100 * 252 * ex[mm].mean():>8.1f}%{100 * np.mean(r[mm] > 0):>8.0f}%"
            )
    print("\nContrasts (annualised difference, 90% block-bootstrap interval)")
    for name, (a_, b_) in CONTRASTS.items():
        ma, mb = (a_ & K).to_numpy(), (b_ & K).to_numpy()
        dr = 252 * (r[ma].mean() - r[mb].mean())
        de = 252 * (ex[ma].mean() - ex[mb].mean())
        lr, hr = boot(r[K], ma[K], mb[K])
        le, he = boot(ex[K], ma[K], mb[K])
        verdict[name].append((lr > 0 or hr < 0, le > 0 or he < 0))
        print(
            f"  {name:<34} v2: {100 * dr:+7.1f} pts [{100 * lr:+.1f}, {100 * hr:+.1f}]   excess over index: {100 * de:+7.1f} pts [{100 * le:+.1f}, {100 * he:+.1f}]"
        )
print("\n=== READ (frozen rule: the 90% interval excludes 0 at BOTH 10 and 20 slots)")
for name, v in verdict.items():
    print(
        f"  {name:<34} v2 return: {'EXISTS' if all(x[0] for x in v) else 'no evidence'}   excess over index: {'EXISTS' if all(x[1] for x in v) else 'no evidence'}"
    )
