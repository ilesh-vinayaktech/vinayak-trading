# ruff: noqa: E501, E741
"""Intraday test: can the stocks' own 1-minute bars say which stocks rise or fall over the next 60 minutes, after INTRADAY (MIS) costs?

Row = (stock, day, decision time). Decisions are taken at the close of minute 59, 119, 179, 239 (10:15, 11:15, 12:15, 13:15 IST); every feature uses minutes up to that close only (checked at start-up by a scramble test).
Trade = BUY (long) or SELL (short) at the OPEN of the next minute, closed at the CLOSE of the minute 60 later; no stop. Positions never overlap and never run past 14:15.
Label = the 60-minute return beats the median stock of the same (day, decision time). Features: 15/30/60-minute and since-open returns (in the stock's own volatility units: the mean daily range of the 20 earlier days), gap, VWAP distance, position in the day's range,
relative volume so far, volume share of the last 30 minutes, realised volatility, the previous days' returns, the time of day, and the same returns relative to the median stock (market backdrop).
Model: one pooled HistGradientBoostingClassifier (max_depth 4, lr 0.05, 200 iterations, min_samples_leaf 2000, l2 5): fixed, nothing tuned. Control: same model on shuffled labels.
Folds as the Hold signal study: test 2022 / 2023 / 2024, trained to the end of 2020 / 2021 / 2022. Bars only to the end of the development window (2025-26 is NOT read).
Signals: top 10% by the model's score in each (day, decision time) = long, bottom 10% = short (MIS allows shorting). Costs (owner's intraday charge list, the same on EVERY date): brokerage the lower of 0.03% or Rs 20 per order, STT 0.025% on the sell side, NSE 0.00307% of turnover, stamp duty 0.003% on the buy side, SEBI Rs 10 per crore, GST 18% on brokerage + exchange + SEBI; plus slippage (5 bps + 5 bps per 1% of the previous hour's traded value) on each side.
PRE-REGISTERED PASS BAR (written 2026-11-20 before the first run): pooled over 2022-2024, long+short NET per trade > 0 with the 95% day-block bootstrap CI excluding zero, AND net > 0 in at least 2 of the 3 folds, AND the shuffled-label control's net is lower than the model's.
Anything less: no intraday model. No variant (horizon, deciles, features, hours) is tried after seeing the result; long-only and short-only, by decision time and the top/bottom 5% are REPORTED, not selected from.
usage: study_intraday_mis.py [--db URL] [--start 2016-01-01] [--n 0] [--cache FILE]"""

import argparse
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score
from study_common import BARS, ORDER_VALUE
from winner_v2_common import DEV_END

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
ap.add_argument("--start", default="2016-01-01")
ap.add_argument(
    "--end", default=str(DEV_END), help="last day to load (default: end of the development window)"
)
ap.add_argument(
    "--n", type=int, default=0, help="use a random subset of this many stocks (0 = all liquid)"
)
ap.add_argument(
    "--folds", help="year:train_end:test_start:test_end,... (default: 2022, 2023, 2024)"
)
ap.add_argument("--cache", help="pickle of the feature rows: read if it exists, else written")
ap.add_argument("--min-turnover-cr", type=float, default=5.0)
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
T0, H, SEED = time.time(), 60, 0
KS = (59, 119, 179, 239)
DEFAULT_FOLDS = "2022:2020-12-31:2022-01-01:2022-12-31,2023:2021-12-31:2023-01-01:2023-12-31,2024:2022-12-31:2024-01-01:2024-12-31"
FOLDS = [tuple(x.split(":")) for x in (a.folds or DEFAULT_FOLDS).split(",")]
FEAT = [
    "r15",
    "r30",
    "r60",
    "r_open",
    "gap",
    "vwap_dist",
    "range_pos",
    "range_sofar",
    "relvol",
    "lastshare",
    "rv30",
    "pr1",
    "pr5",
    "prev_pos",
    "kk",
]
CS = ["r30_cs", "r60_cs", "r_open_cs", "mkt_r60"]  # added after the rows of all stocks are together


def shift(x: np.ndarray, n: int = 1) -> np.ndarray:
    y = np.full_like(x, np.nan, dtype="float64")
    y[n:] = x[:-n]
    return y


def stock_rows(
    O: np.ndarray,
    Hh: np.ndarray,
    L: np.ndarray,
    C: np.ndarray,
    V: np.ndarray,
    dates: np.ndarray,
    iid: int,
) -> pd.DataFrame:
    """Rows (day x decision time) of one stock from its (days x 375) minute matrices. Features at (d, k) use minutes 0..k of day d and whole earlier days only."""
    dH, dL, dC = Hh.max(1), L.min(1), C[:, -1]
    dvol = (
        pd.Series(shift((dH - dL) / dC)).rolling(20, min_periods=10).mean().to_numpy()
    )  # mean daily range of the 20 earlier days
    prevC, prevH, prevL = shift(dC), shift(dH), shift(dL)
    cumV, cumPV = np.cumsum(V, 1), np.cumsum(C * V, 1)
    lrm = np.log(C[:, 1:] / C[:, :-1])
    pr1 = np.log(prevC / shift(dC, 2)) / dvol
    pr5 = np.log(prevC / shift(dC, 6)) / dvol
    prev_pos = (prevC - prevL) / np.where(prevH - prevL > 0, prevH - prevL, np.nan)
    gap = np.log(O[:, 0] / prevC) / dvol
    out = []
    for k in KS:
        ck, hi, lo = C[:, k], Hh[:, : k + 1].max(1), L[:, : k + 1].min(1)
        vwap = cumPV[:, k] / np.where(cumV[:, k] > 0, cumV[:, k], np.nan)
        rel = pd.Series(cumV[:, k]).shift(1).rolling(20, min_periods=10).mean().to_numpy()
        tv60 = cumPV[:, k] - (cumPV[:, k - 60] if k >= 60 else 0.0)
        f = pd.DataFrame(
            {
                "r15": np.log(ck / O[:, k - 14]) / dvol,
                "r30": np.log(ck / O[:, k - 29]) / dvol,
                "r60": np.log(ck / O[:, k - 59]) / dvol,
                "r_open": np.log(ck / O[:, 0]) / dvol,
                "gap": gap,
                "vwap_dist": np.log(ck / vwap) / dvol,
                "range_pos": (ck - lo) / np.where(hi - lo > 0, hi - lo, np.nan),
                "range_sofar": (hi - lo) / ck / dvol,
                "relvol": cumV[:, k] / rel,
                "lastshare": (cumV[:, k] - cumV[:, k - 30])
                / np.where(cumV[:, k] > 0, cumV[:, k], np.nan),
                "rv30": lrm[:, k - 30 : k].std(1) / (dvol / np.sqrt(375)),
                "pr1": pr1,
                "pr5": pr5,
                "prev_pos": prev_pos,
                "kk": float(k),
                "tv60": tv60,
                "fwd": C[:, k + H] / O[:, k + 1] - 1,  # the label: never a feature
            }
        )
        f["date"], f["iid"], f["k"] = dates, iid, k
        out.append(f)
    return pd.concat(out, ignore_index=True)


def load_arrays(conn: psycopg.Connection, iid: int) -> tuple[np.ndarray, ...] | None:
    rows = conn.execute(
        "SELECT DISTINCT ON (ts) ts AT TIME ZONE 'Asia/Kolkata', open::float8, high::float8, low::float8, close::float8, volume::float8"
        " FROM bar_1m WHERE instrument_id=%s AND source='kite' AND ts >= %s::date AND ts < %s::date + 1 ORDER BY ts, dataset_version DESC",
        (iid, a.start, a.end),
    ).fetchall()
    if not rows:
        return None
    m = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v"])
    m["mod"] = m["t"].dt.hour * 60 + m["t"].dt.minute - 555  # minutes since 09:15
    m = m[(m["mod"] >= 0) & (m["mod"] < 375)]
    days, di = np.unique(m["t"].dt.normalize().to_numpy(), return_inverse=True)
    mod = m["mod"].to_numpy()
    mats = {}
    for col in ("o", "h", "l", "c", "v"):
        x = np.full((len(days), 375), np.nan)
        x[di, mod] = m[col].to_numpy()
        mats[col] = x
    keep = (~np.isnan(mats["c"])).sum(
        1
    ) >= 300  # a day with many missing minutes (half day, data hole) is dropped
    if keep.sum() < 60:
        return None
    C = pd.DataFrame(mats["c"][keep]).ffill(axis=1).bfill(axis=1).to_numpy()
    fill = lambda x: np.where(np.isnan(x), C, x)  # noqa: E731  a minute with no trade: flat at the last close
    return (
        fill(mats["o"][keep]),
        fill(mats["h"][keep]),
        fill(mats["l"][keep]),
        C,
        np.nan_to_num(mats["v"][keep]),
        days[keep],
    )


def selfcheck(arrs: tuple[np.ndarray, ...]) -> None:
    """Scramble every minute after decision time k on one day: no feature of that day (or any earlier day) at k may change."""
    O, Hh, L, C, V, dates = arrs
    base = stock_rows(O, Hh, L, C, V, dates, 0)
    j, rng = len(dates) // 2, np.random.default_rng(1)
    for k in KS:
        O2, H2, L2, C2, V2 = (x.copy() for x in (O, Hh, L, C, V))
        for x in (O2, H2, L2, C2):
            x[j, k + 1 :] = x[j, k + 1 :] * rng.uniform(0.5, 1.5, 374 - k)
        V2[j, k + 1 :] = rng.uniform(0, 1e6, 374 - k)
        new = stock_rows(O2, H2, L2, C2, V2, dates, 0)
        b, n = base[base["k"] == k].iloc[: j + 1], new[new["k"] == k].iloc[: j + 1]
        cols = [*FEAT, "tv60"]
        assert np.allclose(b[cols].to_numpy(), n[cols].to_numpy(), equal_nan=True), (
            f"LOOK-AHEAD: features at minute {k} changed when later minutes changed"
        )
    print("self-check passed: no feature at a decision time reads a later minute")


def intraday_charges(order: float) -> float:
    """Round-trip statutory + broker charges of one intraday order of `order` rupees (bought and sold), as a fraction of the order value. The owner's list: for Rs 1,00,000 it comes to Rs 82.68."""
    brokerage = 2 * min(0.0003 * order, 20.0)
    exch, sebi = 0.0000307 * 2 * order, 10 / 1e7 * 2 * order
    gst = 0.18 * (brokerage + exch + sebi)
    return (brokerage + 0.00025 * order + exch + 0.00003 * order + sebi + gst) / order


assert (
    abs(intraday_charges(100_000) * 100_000 - 82.68) < 0.05
)  # the owner's worked example (his Rs 20 brokerage per order applies above Rs 66,667)

with psycopg.connect(a.db) as conn:
    if a.cache and Path(a.cache).exists():
        df = pd.read_pickle(a.cache)
        print(f"rows read from {a.cache}: {len(df):,}")
    else:
        daily = conn.execute(
            "SELECT instrument_id, count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY close * volume / 1e7)"
            f" FROM {BARS} WHERE source='kite' AND ts >= %s AND (ts AT TIME ZONE 'Asia/Kolkata')::date <= %s GROUP BY instrument_id",
            (a.start, a.end),
        ).fetchall()
        ids = sorted(
            int(i)
            for i, n, t in daily
            if n >= 400 and t is not None and float(t) >= a.min_turnover_cr
        )
        if 0 < a.n < len(ids):
            ids = sorted(np.random.default_rng(SEED).choice(ids, size=a.n, replace=False).tolist())
        print(f"{len(ids)} liquid stocks, minutes {a.start} to {a.end}")
        parts, checked = [], False
        for n_, iid in enumerate(ids):
            arrs = load_arrays(conn, iid)
            if arrs is None:
                continue
            if not checked:
                selfcheck(arrs)
                checked = True
            O, Hh, L, C, V, days = arrs
            parts.append(stock_rows(O, Hh, L, C, V, days, iid))
            if n_ % 25 == 0:
                print(f"  {n_ + 1}/{len(ids)} stocks, {time.time() - T0:.0f}s", flush=True)
        df = pd.concat(parts, ignore_index=True)
        del parts
        print(
            "share of missing values per column:",
            df[[*FEAT, "tv60", "fwd"]].isna().mean().round(3).to_dict(),
        )
        df = df.replace([np.inf, -np.inf], np.nan).dropna(subset=[*FEAT, "tv60", "fwd"])
        df["excess"] = df["fwd"] - df.groupby(["date", "k"])["fwd"].transform("median")
        print(
            f"{len(df):,} rows after dropping missing values; stocks per (day, decision time): median {df.groupby(['date', 'k'])['iid'].transform('size').median():.0f}"
        )
        df = df[df.groupby(["date", "k"])["iid"].transform("size") >= 30].copy()
        g = df.groupby(["date", "k"])
        for c in ("r30", "r60", "r_open"):
            df[c + "_cs"] = df[c] - g[c].transform("median")
        df["mkt_r60"] = g["r60"].transform("median")
        df = df.sort_values(["date", "k", "iid"]).reset_index(drop=True)
        for c in (*FEAT, *CS, "fwd", "excess", "tv60"):
            df[c] = df[c].astype("float32")
        if a.cache:
            df.to_pickle(a.cache)
    # cost of one round trip on each row: the charge list above + slippage, as a fraction of the order value
    charges = intraday_charges(float(ORDER_VALUE))
    slip = (
        np.minimum(
            5 + 500 * float(ORDER_VALUE) / np.maximum(df["tv60"].to_numpy(dtype="float64"), 1.0),
            1000,
        )
        / 1e4
    )
    df["cost"] = (charges + 2 * slip).astype("float32")

X = [*FEAT, *CS]
print(
    f"{len(df):,} rows, {df['iid'].nunique()} stocks, {df['date'].nunique()} days, {len(X)} features; charges {100 * charges:.4f}% + slippage, mean round-trip cost {100 * df['cost'].mean():.3f}%; {time.time() - T0:.0f}s\n"
)


def boot(
    x: np.ndarray, d: np.ndarray, block: int = 15, reps: int = 1000
) -> tuple[float, float, float]:
    """Mean of per-day means with a 15-day moving-block bootstrap."""
    s = pd.Series(x).groupby(d).mean().sort_index().to_numpy()
    n = len(s)
    starts = np.random.default_rng(SEED).integers(0, n, (reps, -(-n // block)))
    est = s[((starts[:, :, None] + np.arange(block)) % n).reshape(reps, -1)[:, :n]].mean(1)
    return float(s.mean()), float(np.percentile(est, 2.5)), float(np.percentile(est, 97.5))


def trades(te: pd.DataFrame, q: np.ndarray, lo: float = 0.1) -> pd.DataFrame:
    """Long the top `lo` share, short the bottom `lo` share of every (day, decision time): net of the round-trip cost."""
    long, short = q >= 1 - lo, q <= lo
    t = pd.concat(
        [
            pd.DataFrame(
                {
                    "date": te["date"][long],
                    "k": te["k"][long],
                    "side": "long",
                    "gross": te["fwd"][long],
                    "cost": te["cost"][long],
                }
            ),
            pd.DataFrame(
                {
                    "date": te["date"][short],
                    "k": te["k"][short],
                    "side": "short",
                    "gross": -te["fwd"][short],
                    "cost": te["cost"][short],
                }
            ),
        ]
    )
    t["net"] = t["gross"] - t["cost"]
    return t


def line(label: str, t: pd.DataFrame) -> tuple[float, float, float]:
    b = boot(t["net"].to_numpy(dtype="float64"), t["date"].to_numpy())
    print(
        f"  {label:<26}{len(t):>9,}{100 * t['gross'].mean():>+8.3f}{100 * t['cost'].mean():>8.3f}{100 * t['net'].mean():>+8.3f}  [{100 * b[1]:+.3f},{100 * b[2]:+.3f}]  win {100 * (t['net'] > 0).mean():.0f}%"
    )
    return b


HDR = f"  {'':<26}{'trades':>9}{'gross%':>8}{'cost%':>8}{'net%':>8}  net 95% CI (day blocks)"
ALL: dict[str, list[pd.DataFrame]] = {"model": [], "control": []}
for yr, tr_end, t0, t1 in FOLDS:
    tr = df[df["date"] <= pd.Timestamp(tr_end)]
    te = df[(df["date"] >= pd.Timestamp(t0)) & (df["date"] <= pd.Timestamp(t1))].reset_index(
        drop=True
    )
    y = (tr["excess"] > 0).to_numpy(dtype="int8")

    def fit(yy: np.ndarray) -> HistGradientBoostingClassifier:
        return HistGradientBoostingClassifier(
            max_depth=4,
            learning_rate=0.05,
            max_iter=200,
            min_samples_leaf=2000,
            l2_regularization=5.0,
            random_state=SEED,
        ).fit(tr[X].to_numpy(), yy)  # noqa: B023

    p = fit(y).predict_proba(te[X].to_numpy())[:, 1]
    pc = fit(np.random.default_rng(SEED).permutation(y)).predict_proba(te[X].to_numpy())[:, 1]
    yt = (te["excess"] > 0).to_numpy(dtype="int8")
    print(
        f"=== test {yr}: trained on {len(tr):,} rows to {tr_end}, tested on {len(te):,} rows ({te['date'].nunique()} days); AUC model {roc_auc_score(yt, p):.4f}  control {roc_auc_score(yt, pc):.4f}; {time.time() - T0:.0f}s"
    )
    print(HDR)
    for nm, pp in (("model", p), ("control", pc)):
        q = pd.Series(pp).groupby([te["date"], te["k"]]).rank(pct=True).to_numpy()
        t = trades(te, q)
        ALL[nm].append(t)
        line(f"{nm} long+short (10%)", t)
        if nm == "model":
            line("  long only", t[t["side"] == "long"])
            line("  short only", t[t["side"] == "short"])
            line("  top/bottom 5%", trades(te, q, 0.05))
    base = te[["date", "fwd", "cost"]]
    print(
        f"  {'every stock, long':<26}{len(base):>9,}{100 * base['fwd'].mean():>+8.3f}{100 * base['cost'].mean():>8.3f}{100 * (base['fwd'] - base['cost']).mean():>+8.3f}"
    )

print(f"\n=== POOLED over test years {FOLDS[0][0]}-{FOLDS[-1][0]}")
print(HDR)
res = {}
for nm in ("model", "control"):
    pooled = pd.concat(ALL[nm])
    res[nm] = line(f"{nm} long+short (10%)", pooled)
    if nm == "model":
        line("  long only", pooled[pooled["side"] == "long"])
        line("  short only", pooled[pooled["side"] == "short"])
        for k in KS:
            line(f"  decision minute {k}", pooled[pooled["k"] == k])
fold_nets = [float(t["net"].mean()) for t in ALL["model"]]
ok = (
    res["model"][1] > 0
    and sum(n > 0 for n in fold_nets) >= 2
    and res["control"][0] < res["model"][0]
)
print(f"\nfold nets (model): {' / '.join(f'{100 * n:+.3f}%' for n in fold_nets)}")
print(
    f"PRE-REGISTERED BAR: pooled net {100 * res['model'][0]:+.3f}% CI [{100 * res['model'][1]:+.3f},{100 * res['model'][2]:+.3f}], folds > 0: {sum(n > 0 for n in fold_nets)}/{len(fold_nets)}, control net {100 * res['control'][0]:+.3f}%  ->  {'PASS' if ok else 'FAIL'}"
)
print(f"total {time.time() - T0:.0f}s")
