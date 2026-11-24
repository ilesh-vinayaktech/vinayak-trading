# ruff: noqa: E501, E741
"""CCI CORRECTION FILTER on a daily ATR breakout (2026-11-24). RESEARCH ONLY, development data only (before the holdout start; the holdout is never read).
Base (the pasted NASDAQ model, applied to liquid NSE stocks): buy-stop at ref + 0.8 x ATR(40), exit at the close of the same day (MIS, flat). ref = yesterday's close (A, the headline) or yesterday's low (B, the literal reading of the paste).
Fill = max(open, trigger) when the day's high reaches the trigger. ATR(40) = Wilder, through yesterday. Liquid = median 20-day traded value (through yesterday) above Rs 5 crore.
Filter F: lowest CCI(27, typical price, SMA) over the 18 sessions up to yesterday's close < -100.
Cost: the owner's intraday charge list (intraday_lib.intraday_charges) + slippage 5 bps + 5 bps per 1% participation, order Rs 1,00,000, last-hour traded value taken as daily turnover / 6.
Frozen read: F HELPS only if, for the headline base A, ALL hold: (1) F-trades net mean > 0 with one-sided Newey-West p < 0.05 on per-day means; (2) F net - unfiltered net > 0 and above the 95th percentile of
random twins that keep the same share of trades; (3) F net > unfiltered net in at least 4 of the 6 years 2019-2024. Otherwise it adds nothing.
usage: study_cci_filter.py [--db URL]"""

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
from study_behaviours import nw_mean_p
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
        f" FROM {BARS} WHERE source='kite' AND ts >= '2018-01-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
df = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
M = {k: df.pivot(index="d", columns="iid", values=k).sort_index() for k in "ohlcv"}
O, H, L, C, V = (M[k].to_numpy() for k in "ohlcv")
days = pd.DatetimeIndex(M["o"].index)
T, N = C.shape


def shift(x: np.ndarray, n: int = 1) -> np.ndarray:
    y = np.full_like(x, np.nan)
    y[n:] = x[:-n]
    return y


pc = shift(C)
tr = np.fmax(H - L, np.fmax(np.abs(H - pc), np.abs(L - pc)))
atr = shift(
    pd.DataFrame(tr).ewm(alpha=1 / 40, adjust=False, min_periods=40).mean().to_numpy()
)  # through yesterday
tv = C * V
liq = shift(pd.DataFrame(tv).rolling(20, min_periods=15).median().to_numpy()) > 5e7
# CCI(27) of typical price, computed per column chunk; lowest over the last 18 values through yesterday
tp = (H + L + C) / 3
cci = np.full((T, N), np.nan)
for s in range(0, N, 100):
    x = tp[:, s : s + 100]
    w = sliding_window_view(x, 27, axis=0)  # (T-26, n, 27)
    m = w.mean(2)
    mad = np.abs(w - m[:, :, None]).mean(2)
    cci[26:, s : s + 100] = (x[26:] - m) / (0.015 * np.where(mad > 0, mad, np.nan))
low18 = shift(pd.DataFrame(cci).rolling(18, min_periods=18).min().to_numpy())
corr = low18 < -100
slip = lambda v: np.minimum(5 + 500 * ORDER / np.maximum(v / 6, 1.0), 1000) / 1e4  # noqa: E731
chg = intraday_charges(ORDER)
yr = days.year.to_numpy()
ok_year = (yr >= 2019) & (yr <= 2024)


def run(ref: np.ndarray, name: str) -> None:
    trig = ref + 0.8 * atr
    hit = liq & (H >= trig) & np.isfinite(trig) & ok_year[:, None] & np.isfinite(low18)
    fill = np.maximum(O, trig)
    net = C / fill - 1 - chg - 2 * slip(tv)
    di, ii = np.nonzero(hit)
    r, f = net[di, ii], corr[di, ii]
    print(f"\n=== base {name}: {len(r):,} trades 2019-2024, F keeps {100 * f.mean():.1f}% ===")
    out = {}
    for lab, mask in (("all", np.ones_like(f)), ("F  ", f), ("notF", ~f)):
        x = r[mask]
        dm = pd.Series(x).groupby(di[mask]).mean().to_numpy()
        m, p = nw_mean_p(dm, 5)
        print(
            f"  {lab}: n {mask.sum():>8,}  net mean {100 * x.mean():+.3f}%  median {100 * np.median(x):+.3f}%  win {100 * (x > 0).mean():.1f}%  per-day mean {100 * m:+.3f}% p {p:.3f}"
        )
        out[lab] = (x.mean(), p)
    yrs = 0
    for y in range(2019, 2025):
        k = yr[di] == y
        mf, ma = r[k & f].mean(), r[k].mean()
        yrs += mf > ma
        print(
            f"    {y}: all {100 * ma:+.3f}%  F {100 * mf:+.3f}% (n {int((k & f).sum()):,})  F-all {100 * (mf - ma):+.3f}%"
        )
    # random twins: same keep share within each year
    rng = np.random.default_rng(20261124)
    base, diffs = r.mean(), np.empty(DRAWS)
    keep = np.zeros(len(r), bool)
    ydi = yr[di]
    idx = {y: np.nonzero(ydi == y)[0] for y in range(2019, 2025)}
    for k in range(DRAWS):
        keep[:] = False
        for ix in idx.values():
            keep[rng.choice(ix, int(f[ix].sum()), replace=False)] = True
        diffs[k] = r[keep].mean() - base
    d = r[f].mean() - base
    q95 = np.quantile(diffs, 0.95)
    print(
        f"  F - all {100 * d:+.3f}%  random-twin 95th pct {100 * q95:+.3f}%  twins beating F {100 * (diffs >= d).mean():.1f}%  years F better {yrs}/6"
    )
    ver = out["F  "][0] > 0 and out["F  "][1] < 0.05 and d > q95 and yrs >= 4
    print(f"  FROZEN READ: {'F HELPS' if ver else 'F adds nothing'}")


run(pc, "A (ref = yesterday's close)")
run(shift(L), "B (ref = yesterday's low)")
