# ruff: noqa: E501, E741
"""Owner's intraday rule (2026-11-24): mark the high/low of the first 30 minutes (09:15-09:45); wait for one side to break; enter if the break is backed by volume; stop on the OTHER side of the range; out by 15:10 (no target).
Rules fixed before the run (same bars, costs and bootstrap as study_intraday_json.py; 2025-26 holdout NOT read):
 break   = a 5-min close beyond the range, first bar 09:45, last signal 13:00; entry at the next bar's open; one trade per stock per day.
 volume  = that bar's volume >= 1.5x the average of the same slot over the 20 earlier days (relvol_bar).
 A       = the FIRST close outside the range decides the side; no volume -> no trade that day.
 B       = wait for the first volume-backed close outside the range (a weak break is ignored).
 control = A's entries held to 15:10 with NO stop (does the entry carry anything, or does the stop only add cost?).
Pass bar as in study_intraday_json.py: net > 0, 95% day-block CI above 0, >= 4 of 6 years positive, >= 2,000 trades.
usage: study_orb30_stop_other_side.py [--n 0] [--workers 3]"""

import argparse
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from intraday_lib import features, intraday_charges, prepare
from study_intraday_json import boot

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "intraday5m"
ORDER = 20_000.0
CH = intraday_charges(ORDER)
TX, W1, K, RV = 70, 45, 6, 1.5  # 15:10 bar, 13:00 bar, range = first 6 bars, volume multiple
VARS = ("A", "B", "A_nostop")


def one_stock(iid: int) -> pd.DataFrame:
    z = np.load(CACHE / f"{iid}.npz")
    O, H, L, C, V, days = prepare(z)
    rv = features(O, H, L, C, V)["relvol_bar"]
    tv = np.cumsum(C * V, 1)
    hi, lo = H[:, :K].max(1), L[:, :K].min(1)
    rows = []
    for d in range(len(days)):
        if not (np.isfinite(hi[d]) and hi[d] > lo[d]):
            continue
        up, dn = C[d, K : W1 + 1] > hi[d], C[d, K : W1 + 1] < lo[d]
        brk = up | dn
        vol = np.nan_to_num(rv[d, K : W1 + 1]) >= RV
        for v in VARS:
            m = brk & vol if v == "B" else brk
            if not m.any():
                continue
            i0 = K + int(np.argmax(m))
            if v != "B" and not vol[i0 - K]:
                continue
            long = bool(up[i0 - K])
            sgn = 1 if long else -1
            e = O[d, i0 + 1]
            stop = lo[d] if long else hi[d]
            px, reason = C[d, TX], "time"
            if v != "A_nostop":
                for j in range(i0 + 1, TX + 1):
                    if long and L[d, j] <= stop:
                        px, reason = min(O[d, j], stop), "stop"
                        break
                    if not long and H[d, j] >= stop:
                        px, reason = max(O[d, j], stop), "stop"
                        break
            t60 = tv[d, i0] - (tv[d, i0 - 12] if i0 >= 12 else 0.0)
            cost = CH + 2 * min(5 + 500 * ORDER / max(t60, 1.0), 1000) / 1e4
            rows.append(
                (v, days[d], long, sgn * (px / e - 1), cost, reason == "stop", abs(e - stop) / e)
            )
    return pd.DataFrame(rows, columns=["v", "date", "long", "gross", "cost", "stopped", "risk"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    ids = sorted(int(p.stem) for p in CACHE.glob("*.npz"))[: a.n or None]
    with Pool(a.workers) as p:
        T = pd.concat(p.imap_unordered(one_stock, ids, chunksize=4))
    T["net"] = T["gross"] - T["cost"]
    T["date"] = pd.to_datetime(T["date"])
    T = T[T["date"].dt.year <= 2024]
    out = []
    for v in VARS:
        for side, sel in (("ALL", slice(None)), ("LONG", True), ("SHORT", False)):
            t = T[T["v"] == v]
            t = t if side == "ALL" else t[t["long"] == sel]
            if t.empty:
                continue
            d = t.groupby("date").agg(n=("net", "size"), net=("net", "sum"))
            m, lo_, hi_, _ = boot(d["n"].to_numpy(), d["net"].to_numpy())
            yr = (t.groupby(t["date"].dt.year)["net"].mean() * 100).round(2).tolist()
            out.append(
                dict(
                    variant=v,
                    side=side,
                    trades=len(t),
                    gross=round(100 * t["gross"].mean(), 3),
                    cost=round(100 * t["cost"].mean(), 3),
                    net=round(100 * m, 3),
                    ci=f"{100 * lo_:.2f}..{100 * hi_:.2f}",
                    win=round(100 * (t["net"] > 0).mean(), 1),
                    stopped=round(100 * t["stopped"].mean(), 1),
                    risk_pct=round(100 * t["risk"].median(), 2),
                    years_pos=f"{sum(y > 0 for y in yr)}/{len(yr)}",
                    years=yr,
                )
            )
    R = pd.DataFrame(out)
    pd.set_option("display.width", 250, "display.max_columns", 30, "display.max_colwidth", 60)
    print(R.to_string(index=False))
    R.to_csv(ROOT / "docs" / "orb30-stop-other-side-results.csv", index=False)


if __name__ == "__main__":
    main()
