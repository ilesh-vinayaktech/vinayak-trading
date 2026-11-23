# ruff: noqa: E501, E741
"""Long-only intraday strategies with a FIXED NUMBER OF SHARES (1000) entered in tranches (500, then 300, then 200 on confirmation) versus the same signal bought all at once, with a cap on new positions per day.
Rules, simulator and costs (per order, in rupees): scripts/intraday_lib.py (`simulate_scaled`). Strategies: scripts/intraday_strategies_scale.json (fixed in advance; nothing tuned). Bars 2019-2024 only, holdout 2025-26 NOT read.
A position = one stock, one day. DAILY CAP: at most CAP (default 5) new positions a day across all 395 stocks, the earliest signal first (ties random, seed 0): the owner does not want a trade on every signal. The uncapped result is printed too.
Return is NET RUPEES / RUPEES BOUGHT (a 1000-share position is Rs 1-30 lakh depending on the share price, so a % of the amount invested is the comparable number); Rs per position is shown as well.
PRE-REGISTERED PASS BAR (written 2026-11-21 before the first run), on the CAPPED trades: net % of invested > 0 with the 95% day-block bootstrap CI (20-day blocks) excluding zero, AND net > 0 in at least 4 of the 6 years, AND at least 1,000 positions, AND above the BASE_0930_ALLIN baseline capped the same way.
A pair is also compared: does SCALED beat ALLIN of the same setup on net %? ~20 more trials on top of the 108 before; a CI above zero at 99.95% is marked STRICT.
usage: study_intraday_scale.py [--cap 5] [--workers 4] [--out docs/intraday-scale-results.csv]"""

import argparse
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from intraday_lib import features, load_strategies, prepare, selfcheck, simulate_scaled
from study_intraday_json import boot

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "intraday5m"
YEARS = range(2019, 2025)
STRATS: list[dict] = []
PATH = str(ROOT / "scripts" / "intraday_strategies_scale.json")


def init(path: str) -> None:
    global STRATS
    probe = features(
        *(
            np.full((30, 75), 100.0) + np.random.default_rng(0).normal(0, 0.1, (30, 75))
            for _ in range(5)
        )
    )
    STRATS = load_strategies(path, set(probe))


def one_stock(iid: int) -> dict[str, pd.DataFrame]:
    O, H, L, C, V, days = prepare(np.load(CACHE / f"{iid}.npz"))
    F = features(O, H, L, C, V)
    out = {}
    for s in STRATS:
        t = simulate_scaled(s, F, O, H, L, C, V)
        if len(t):
            t["date"], t["iid"] = days[t["day"].to_numpy()], iid
            out[s["strategy_id"]] = t.drop(columns="day")
    return out


def summarise(t: pd.DataFrame) -> dict:
    d = (
        t.groupby("date")
        .agg(
            n=("net", "size"),
            buy=("buy_value", "sum"),
            net=("net", "sum"),
            gross=("gross", "sum"),
            cost=("cost", "sum"),
        )
        .sort_index()
    )
    m, lo, hi, strict = boot(d["buy"].to_numpy(), d["net"].to_numpy())
    yr = t.assign(y=pd.DatetimeIndex(t["date"]).year).groupby("y")[["buy_value", "net"]].sum()
    return {
        "positions": len(t),
        "per_day": len(t) / len(d),
        "avg_value_lakh": t["buy_value"].mean() / 1e5,
        "gross_pct": 100 * d["gross"].sum() / d["buy"].sum(),
        "cost_pct": 100 * d["cost"].sum() / d["buy"].sum(),
        "net_pct": 100 * m,
        "ci_lo": 100 * lo,
        "ci_hi": 100 * hi,
        "ci_strict": 100 * strict,
        "net_rs": t["net"].mean(),
        "win_pct": 100 * (t["net"] > 0).mean(),
        "held_min": 5 * t["held"].mean(),
        "full_pct": 100 * (t["ntr"] == t["ntr"].max()).mean() if t["ntr"].max() > 1 else np.nan,
        **{
            f"net_{y}": (
                100 * yr.loc[y, "net"] / yr.loc[y, "buy_value"] if y in yr.index else np.nan
            )
            for y in YEARS
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap", type=int, default=5)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument(
        "--rank",
        choices=("time", "relvol"),
        default="time",
        help="which signals the daily cap keeps: the earliest (ties random) or the highest relative volume (relvol_cum at the signal bar; fixed rule, no tuning)",
    )
    ap.add_argument(
        "--min-turnover-cr",
        type=float,
        default=0.0,
        help="only stocks whose median daily traded value (Rs crore, 2019-24) is at least this: 1000 shares must be a small share of the volume for the slippage model to hold",
    )
    ap.add_argument("--out", default=str(ROOT / "docs" / "intraday-scale-results.csv"))
    a = ap.parse_args()
    t0 = time.time()
    ids = sorted(int(p.stem) for p in CACHE.glob("*.npz"))
    if a.min_turnover_cr:

        def turnover(i: int) -> float:
            z = np.load(CACHE / f"{i}.npz")
            return float(np.median(np.nansum(z["c"] * z["v"], 1)) / 1e7)

        ids = [i for i in ids if turnover(i) >= a.min_turnover_cr]
    init(PATH)
    selfcheck(*prepare(np.load(CACHE / f"{ids[0]}.npz"))[:5])
    print(
        f"self-check passed. {len(STRATS)} strategies, {len(ids)} stocks, cap {a.cap} new positions a day",
        flush=True,
    )
    parts: dict[str, list[pd.DataFrame]] = {}
    with Pool(a.workers, initializer=init, initargs=(PATH,)) as p:
        for k, res in enumerate(p.imap_unordered(one_stock, ids, chunksize=4)):
            for sid, t in res.items():
                parts.setdefault(sid, []).append(t)
            if k % 50 == 0:
                print(f"  {k + 1}/{len(ids)} stocks, {time.time() - t0:.0f}s", flush=True)
    rng = np.random.default_rng(0)
    rows = []
    for s in STRATS:
        sid = s["strategy_id"]
        if sid not in parts:
            continue
        t = pd.concat(parts[sid], ignore_index=True)
        t["r"] = rng.random(len(t))
        capped = (
            (
                t.sort_values(["date", "slot", "r"])
                if a.rank == "time"
                else t.assign(nr=-t["relvol"].fillna(-1)).sort_values(["date", "nr", "r"])
            )
            .groupby("date")
            .head(a.cap)
        )
        for label, x in (("capped", capped), ("uncapped", t)):
            rows.append({"strategy_id": sid, "version": label, **summarise(x)})
    res = pd.DataFrame(rows)
    yrs = [f"net_{y}" for y in YEARS]
    base = res[(res.strategy_id == "BASE_0930_ALLIN") & (res.version == "capped")]["net_pct"].iloc[
        0
    ]

    def verdict(r: pd.Series) -> str:
        if r["version"] != "capped":
            return ""
        if r["positions"] < 1000:
            return "TOO FEW"
        ok = r["ci_lo"] > 0 and (r[yrs] > 0).sum() >= 4 and r["net_pct"] > base
        return ("PASS-STRICT" if r["ci_strict"] > 0 else "PASS") if ok else "FAIL"

    res["verdict"] = res.apply(verdict, axis=1)
    res.to_csv(a.out, index=False, float_format="%.4f")
    for label in ("capped", "uncapped"):
        print(
            f"\n=== {label.upper()} ({'<= ' + str(a.cap) + ' new positions a day' if label == 'capped' else 'every signal'}); net as % of rupees bought"
        )
        print(
            f"{'strategy':<26}{'pos':>8}{'/day':>6}{'Rs lakh':>8}{'gross%':>8}{'cost%':>7}{'net%':>8}  {'95% CI':<17}{'Rs/pos':>8}{'win%':>5}{'full%':>6}  years 2019..2024  verdict"
        )
        for _, r in res[res.version == label].iterrows():
            ys = " ".join(f"{r[y]:+.2f}" if pd.notna(r[y]) else "  n/a" for y in yrs)
            print(
                f"{r['strategy_id']:<26}{r['positions']:>8,}{r['per_day']:>6.1f}{r['avg_value_lakh']:>8.1f}{r['gross_pct']:>+8.3f}{r['cost_pct']:>7.3f}{r['net_pct']:>+8.3f}  [{r['ci_lo']:+.3f},{r['ci_hi']:+.3f}]{r['net_rs']:>+8.0f}{r['win_pct']:>5.0f}{r['full_pct']:>6.0f}  {ys}  {r['verdict']}"
            )
    print(
        f"\n{res[res.version == 'capped']['verdict'].value_counts().to_dict()}  total {time.time() - t0:.0f}s; written {a.out}"
    )


if __name__ == "__main__":
    main()
