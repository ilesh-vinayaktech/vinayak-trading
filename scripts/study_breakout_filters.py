# ruff: noqa: E501, E741
"""FILTER SEARCH on the daily ATR breakout of study_cci_filter.py (base A: buy-stop yesterday's close + 0.8 ATR(40), exit at close, MIS cost). RESEARCH ONLY, dev data only (holdout never read).
Every filter uses data through YESTERDAY only. ~25 single filters + CCI pairs are tried, so: SELECT on 2019-21 (train), CONFIRM on 2022-24 (test) with a fixed rule, never re-tune on test.
Per filter: kept share, gross and net mean, net lift vs all trades, random-twin p (same keep share per year, 1000 draws), Benjamini-Hochberg q across all filters on train.
Frozen read: a filter is a LEAD only if train q < 0.05 AND train lift > 0 AND test lift > 0 with test twin p < 0.05 AND test net mean of kept trades > 0. A lead must also earn net > 0 in at least 4 of 6 years.
usage: study_breakout_filters.py [--db URL]"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from numpy.lib.stride_tricks import sliding_window_view

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intraday_lib import intraday_charges
from study_behaviours import bh_q
from study_common import BARS

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
END = json.loads(
    (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
)["holdout_start"]
ORDER, DRAWS = 100_000.0, 1000
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND ts >= '2017-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
df = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
M = {k: df.pivot(index="d", columns="iid", values=k).sort_index() for k in "ohlcv"}
O, H, L, C, V = (M[k].to_numpy() for k in "ohlcv")
days = pd.DatetimeIndex(M["o"].index)
T, N = C.shape
P = lambda x: pd.DataFrame(x)  # noqa: E731


def sh(x: np.ndarray, n: int = 1) -> np.ndarray:
    y = np.full_like(x, np.nan)
    y[n:] = x[:-n]
    return y


pc = sh(C)
tr = np.fmax(H - L, np.fmax(np.abs(H - pc), np.abs(L - pc)))
atr = sh(P(tr).ewm(alpha=1 / 40, adjust=False, min_periods=40).mean().to_numpy())
tv = C * V
liq = sh(P(tv).rolling(20, min_periods=15).median().to_numpy()) > 5e7
tp = (H + L + C) / 3


def cci(n: int) -> np.ndarray:
    out = np.full((T, N), np.nan)
    for s in range(0, N, 100):
        x = tp[:, s : s + 100]
        w = sliding_window_view(x, n, axis=0)
        m = w.mean(2)
        mad = np.abs(w - m[:, :, None]).mean(2)
        out[n - 1 :, s : s + 100] = (x[n - 1 :] - m) / (0.015 * np.where(mad > 0, mad, np.nan))
    return out


def rsi(n: int) -> np.ndarray:
    d = np.diff(C, axis=0, prepend=np.nan)
    up = P(np.where(d > 0, d, 0.0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().to_numpy()
    dn = P(np.where(d < 0, -d, 0.0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().to_numpy()
    return 100 - 100 / (1 + up / np.where(dn > 0, dn, np.nan))


roll = lambda x, n, f: getattr(P(x).rolling(n, min_periods=n), f)().to_numpy()  # noqa: E731
sma = lambda n: roll(C, n, "mean")  # noqa: E731
ret = lambda n: C / sh(C, n) - 1  # noqa: E731
ret1 = ret(1)
mkt = np.nanmean(np.where(liq, ret1, np.nan), axis=1)  # equal-weight liquid market daily return
mkt_idx = np.exp(np.nancumsum(mkt))
mkt_sma50 = pd.Series(mkt_idx).rolling(50).mean().to_numpy()
mkt_up = sh(
    (mkt_idx > mkt_sma50)[:, None] * np.ones((1, N))
)  # market above its 50d average, through yesterday
mkt_5d = sh((pd.Series(mkt_idx).pct_change(5).to_numpy())[:, None] * np.ones((1, N)))
hi20, lo20, hi252 = roll(C, 20, "max"), roll(C, 20, "min"), roll(C, 252, "max")
vol20 = roll(V, 20, "mean")
rng_ = H - L
atrp = atr / pc
c27, c14 = cci(27), cci(14)
F = {  # name -> boolean array (T, N), all through yesterday
    "CCI27 low18<-100 (pasted)": sh(roll(c27, 18, "min")) < -100,
    "CCI27 low18<-150": sh(roll(c27, 18, "min")) < -150,
    "CCI14 low10<-100": sh(roll(c14, 10, "min")) < -100,
    "CCI27 yesterday<0": sh(c27) < 0,
    "CCI27 yesterday>+100 (strong)": sh(c27) > 100,
    "RSI14 low10<30": sh(roll(rsi(14), 10, "min")) < 30,
    "RSI14 yesterday>60": sh(rsi(14)) > 60,
    "RSI14 yesterday<40": sh(rsi(14)) < 40,
    "close>SMA200": sh(C) > sh(sma(200)),
    "close<SMA200": sh(C) < sh(sma(200)),
    "close>SMA50": sh(C) > sh(sma(50)),
    "close<SMA50": sh(C) < sh(sma(50)),
    "5d return<-5%": sh(ret(5)) < -0.05,
    "5d return>+5%": sh(ret(5)) > 0.05,
    "yesterday down day": sh(ret1) < 0,
    "yesterday NR7 (narrowest of 7)": sh(rng_) <= sh(roll(rng_, 7, "min")),
    "yesterday volume>1.5x 20d": sh(V) > 1.5 * sh(vol20),
    "yesterday volume<0.7x 20d": sh(V) < 0.7 * sh(vol20),
    "within 5% of 20d low": sh(C) < 1.05 * sh(lo20),
    "within 3% of 20d high": sh(C) > 0.97 * sh(hi20),
    "within 10% of 52w high": sh(C) > 0.90 * sh(hi252),
    "ATR% high (>3%)": atrp > 0.03,
    "ATR% low (<1.5%)": atrp < 0.015,
    "gap up at open>0.5 ATR": (O - pc) > 0.5 * atr,
    "gap down at open": O < pc,
    "market above 50d avg": mkt_up > 0,
    "market below 50d avg": mkt_up == 0,
    "market 5d return<-2%": mkt_5d < -0.02,
}
F["CCI27 + RSI14 dip (both)"] = F["CCI27 low18<-100 (pasted)"] & F["RSI14 low10<30"]
F["CCI27 + close>SMA200"] = F["CCI27 low18<-100 (pasted)"] & F["close>SMA200"]
F["CCI27 + market above 50d"] = F["CCI27 low18<-100 (pasted)"] & F["market above 50d avg"]
F["CCI27 + volume>1.5x"] = F["CCI27 low18<-100 (pasted)"] & F["yesterday volume>1.5x 20d"]
F["CCI27 + gap up>0.5 ATR"] = F["CCI27 low18<-100 (pasted)"] & F["gap up at open>0.5 ATR"]

slip = lambda v: np.minimum(5 + 500 * ORDER / np.maximum(v / 6, 1.0), 1000) / 1e4  # noqa: E731
cost = intraday_charges(ORDER) + 2 * slip(tv)
K = float(os.environ.get("ATR_K", "0.8"))  # breakout distance in ATRs (0.8 = the pasted model)
trig = pc + K * atr
yr = days.year.to_numpy()
hit = (
    liq
    & (H >= trig)
    & np.isfinite(trig)
    & ((yr >= 2019) & (yr <= 2024))[:, None]
    & np.isfinite(c27)
)
fill = np.maximum(O, trig)
gross = C / fill - 1
di, ii = np.nonzero(hit)
g, r, y = gross[di, ii], (gross - cost)[di, ii], yr[di]
print(
    f"K={K}: charges {100 * intraday_charges(ORDER):.3f}% + slippage {100 * (2 * slip(tv))[di, ii].mean():.3f}% | trades/day {len(r) / len(np.unique(di)):.1f}, per year {len(r) / 6:,.0f} | median trade gross {100 * np.median(g):+.3f}%, win-before-cost {100 * (g > 0).mean():.1f}%"
)
print(
    f"base A: {len(r):,} trades, gross {100 * g.mean():+.3f}%, cost {100 * (g - r).mean():.3f}%, net {100 * r.mean():+.3f}%"
)
rng = np.random.default_rng(20261124)


def twin_p(rr: np.ndarray, kept: np.ndarray, yy: np.ndarray) -> tuple[float, float]:
    """Lift of kept vs all (mean), and share of random same-size-per-year twins that lift at least as much."""
    lift = rr[kept].mean() - rr.mean()
    idx = [np.nonzero(yy == v)[0] for v in np.unique(yy)]
    nk = [int(kept[ix].sum()) for ix in idx]
    d = np.empty(DRAWS)
    for k in range(DRAWS):
        s = np.concatenate(
            [rng.choice(ix, n, replace=False) for ix, n in zip(idx, nk, strict=True)]
        )
        d[k] = rr[s].mean() - rr.mean()
    return lift, float((d >= lift).mean())


res = []
for name, arr in F.items():
    kept = arr[di, ii]
    row = {"filter": name, "keep%": 100 * kept.mean()}
    for lab, m in (("tr", y <= 2021), ("te", y >= 2022)):
        rr, kk, yy = r[m], kept[m], y[m]
        if kk.sum() < 500 or (~kk).sum() < 500:
            row.update({f"{lab}_net": np.nan, f"{lab}_lift": np.nan, f"{lab}_p": 1.0})
            continue
        lift, p = twin_p(rr, kk, yy)
        row.update({f"{lab}_net": 100 * rr[kk].mean(), f"{lab}_lift": 100 * lift, f"{lab}_p": p})
    row["gross"] = 100 * g[kept].mean()
    row["yrs_net>0"] = sum(
        r[kept & (y == v)].mean() > 0 for v in range(2019, 2025) if (kept & (y == v)).any()
    )
    res.append(row)
R = pd.DataFrame(res)
R["tr_q"] = bh_q(R["tr_p"].to_numpy())
R["LEAD"] = (
    (R.tr_q < 0.05)
    & (R.tr_lift > 0)
    & (R.te_lift > 0)
    & (R.te_p < 0.05)
    & (R.te_net > 0)
    & (R["yrs_net>0"] >= 4)
)
pd.set_option("display.width", 250, "display.max_columns", 30, "display.max_rows", 100)
print(R.sort_values("te_net", ascending=False).round(3).to_string(index=False))
print("\nLEADS:", list(R[R.LEAD]["filter"]) or "none")
print(
    "best test net of any filter:",
    R.te_net.max().round(3),
    "% per trade (all-trades test net:",
    round(100 * r[y >= 2022].mean(), 3),
    "%)",
)
