# ruff: noqa: E501
"""Build the 5-minute bar cache for the intraday JSON studies: one npz per liquid stock in data/intraday5m/ (gitignored), arrays (days x 75) of o, h, l, c, v with NaN for a missing bar.
Bars are Kite 1-minute bars (source 'kite', newest dataset_version per minute) grouped into 09:15-09:20 ... 15:25-15:30 IST. Window 2019-01-01 to the end of the development window (2025-26 is NOT read).
usage: intraday_cache.py [--workers 4] [--n 0]"""

import argparse
import os
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from winner_v2_common import DEV_END

OUT = Path(__file__).resolve().parent.parent / "data" / "intraday5m"
START = "2019-01-01"
NB = 75
DB = os.environ.get("ALGO_DB_URL")


def build(iid: int) -> int:
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            "SELECT b, (array_agg(open ORDER BY ts))[1]::float8, max(high)::float8, min(low)::float8,"
            " (array_agg(close ORDER BY ts DESC))[1]::float8, sum(volume)::float8 FROM ("
            "  SELECT DISTINCT ON (ts) ts, open, high, low, close, volume,"
            "   time_bucket('5 minutes', ts AT TIME ZONE 'Asia/Kolkata') AS b"
            "  FROM bar_1m WHERE instrument_id=%s AND source='kite' AND ts >= %s::date AND ts < %s::date + 1"
            "  ORDER BY ts, dataset_version DESC) m GROUP BY b ORDER BY b",
            (iid, START, DEV_END),
        ).fetchall()
    if not rows:
        return 0
    m = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"])
    slot = (m["t"].dt.hour * 60 + m["t"].dt.minute - 555) // 5
    ok = (slot >= 0) & (slot < NB)
    m, slot = m[ok], slot[ok]
    days, di = np.unique(m["t"].dt.normalize().to_numpy(), return_inverse=True)
    out = {}
    for col in "ohlcv":
        x = np.full((len(days), NB), np.nan)
        x[di, slot.to_numpy()] = m[col].to_numpy()
        out[col] = x
    keep = (~np.isnan(out["c"])).sum(
        1
    ) >= 60  # a day with many missing bars (half day, data hole) is dropped
    if keep.sum() < 200:
        return 0
    np.savez_compressed(
        OUT / f"{iid}.npz",
        days=days[keep].astype("datetime64[D]"),
        **{k: v[keep] for k, v in out.items()},
    )
    return int(keep.sum())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument(
        "--out-dir",
        help="write here instead of data/intraday5m (the studies that read the default directory stay unchanged)",
    )
    ap.add_argument(
        "--min-turnover-cr",
        type=float,
        default=5.0,
        help="median daily traded value, Rs crore (0 = every stock with data)",
    )
    ap.add_argument("--min-days", type=int, default=400)
    ap.add_argument("--skip-dir", help="leave out stocks already built in this directory")
    a = ap.parse_args()
    if a.out_dir:
        OUT = Path(a.out_dir).resolve()
    if not DB:
        sys.exit("error: set ALGO_DB_URL")
    OUT.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(DB) as conn:
        ids = [
            int(i)
            for (i,) in conn.execute(
                "SELECT instrument_id FROM bar_1d WHERE source='kite' AND ts >= %s AND (ts AT TIME ZONE 'Asia/Kolkata')::date <= %s"
                " GROUP BY instrument_id HAVING count(*) >= %s AND percentile_cont(0.5) WITHIN GROUP (ORDER BY close * volume / 1e7) >= %s ORDER BY 1",
                (START, DEV_END, a.min_days, a.min_turnover_cr),
            ).fetchall()
        ]
    if a.n:
        ids = ids[: a.n]
    skip = {int(f.stem) for f in Path(a.skip_dir).glob("*.npz")} if a.skip_dir else set()
    ids = [i for i in ids if i not in skip and not (OUT / f"{i}.npz").exists()]
    print(f"{len(ids)} stocks to build", flush=True)
    with Pool(a.workers) as p:
        for k, d in enumerate(p.imap_unordered(build, ids)):
            if k % 20 == 0:
                print(f"  {k + 1}/{len(ids)} ({d} days)", flush=True)
    print("done:", len(list(OUT.glob("*.npz"))), "files")
