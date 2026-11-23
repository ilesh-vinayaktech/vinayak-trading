# ruff: noqa: E501, E741
"""Intraday JSON strategies on 5-minute Kite bars: every strategy in scripts/intraday_strategies.json is run over every liquid stock and day of 2019-2024 and judged NET of the owner's intraday costs.
Features, JSON format and simulator: scripts/intraday_lib.py. Bars: scripts/intraday_cache.py (data/intraday5m). Nothing is fitted: the rules are fixed numbers written before the run, so every year is a fair test. 2025-26 (holdout) is NOT read.
One trade = Rs 20,000 per stock per signal, entered at the open of the bar after the signal, closed by stop / target / signal / the time exit (nothing is carried overnight), shorting allowed (MIS).

PRE-REGISTERED PASS BAR (written 2026-11-21 before the first run): per strategy, over all trades 2019-2024, net per trade > 0 with the 95% day-block bootstrap CI (20-day blocks, 2000 draws) excluding zero, AND net > 0 in at least 4 of the 6 calendar years, AND at least 2,000 trades,
AND net per trade above the same-side plain baseline (BASE_<side>_0930: every stock bought / sold short at 09:30, out 15:10), so drift alone does not count. ~88 strategies are tried, so a result that also keeps its CI above zero at 99.95% (about 0.05 / 88 -- Bonferroni) is marked STRICT; plain PASS is a lead to retest on the 2025-26 holdout, not a finding.
No rule is changed after seeing the numbers; variants go into the JSON as NEW strategies and count as new trials.
usage: study_intraday_json.py [--n 0] [--workers 3] [--only ID,ID] [--out docs/intraday-json-results.csv]"""

import argparse
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from intraday_lib import features, intraday_charges, load_strategies, prepare, selfcheck, simulate

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "intraday5m"
ORDER = 20_000.0
CH = intraday_charges(ORDER)
YEARS = range(2019, 2025)
STRATS: list[dict] = []


SCALE = 1.0  # multiplies charges AND slippage (cost-sensitivity experiment); 1.0 = the realistic schedule


def init(path: str, only: str | None, scale: float = 1.0) -> None:
    global STRATS, SCALE
    SCALE = scale
    probe = features(
        *(
            np.full((30, 75), 100.0) + np.random.default_rng(0).normal(0, 0.1, (30, 75))
            for _ in range(5)
        )
    )
    STRATS = load_strategies(path, set(probe))
    if only:
        keep = set(only.split(","))
        STRATS = [s for s in STRATS if s["strategy_id"] in keep]


def one_stock(iid: int) -> dict[str, pd.DataFrame]:
    z = np.load(CACHE / f"{iid}.npz")
    O, H, L, C, V, days = prepare(z)
    F = features(O, H, L, C, V)
    out = {}
    for s in STRATS:
        t = simulate(s, F, O, H, L, C, V, CH, ORDER)
        if len(t) == 0:
            continue
        t["cost"] = t["cost"] * SCALE
        t["date"] = days[t["day"].to_numpy()]
        t["net"] = t["gross"] - t["cost"]
        t["win"] = (t["net"] > 0).astype(int)
        for r in ("stop", "target", "signal", "time"):
            t[f"x_{r}"] = (t["reason"] == r).astype(int)
        out[s["strategy_id"]] = t.groupby("date").agg(
            n=("net", "size"),
            gross=("gross", "sum"),
            cost=("cost", "sum"),
            net=("net", "sum"),
            wins=("win", "sum"),
            held=("held", "sum"),
            x_stop=("x_stop", "sum"),
            x_target=("x_target", "sum"),
            x_signal=("x_signal", "sum"),
            x_time=("x_time", "sum"),
        )
    return out


def boot(n: np.ndarray, net: np.ndarray, block: int = 20, reps: int = 2000) -> tuple[float, ...]:
    """Net per trade with a moving-block bootstrap over days (ratio of sums). Returns mean, 2.5, 97.5, 0.05 percentile."""
    k = len(n)
    starts = np.random.default_rng(0).integers(0, k, (reps, -(-k // block)))
    ix = ((starts[:, :, None] + np.arange(block)) % k).reshape(reps, -1)[:, :k]
    est = net[ix].sum(1) / np.maximum(n[ix].sum(1), 1)
    return float(net.sum() / n.sum()), *(float(np.percentile(est, p)) for p in (2.5, 97.5, 0.05))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--only")
    ap.add_argument(
        "--cost-scale",
        type=float,
        default=1.0,
        help="multiply all costs (0 = free, 0.5 = half, 1.5 = one and a half)",
    )
    ap.add_argument("--strategies", default=str(ROOT / "scripts" / "intraday_strategies.json"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "intraday-json-results.csv"))
    a = ap.parse_args()
    t0 = time.time()
    ids = sorted(int(p.stem) for p in CACHE.glob("*.npz"))
    if a.n:
        ids = ids[: a.n]
    if not ids:
        sys.exit("error: run scripts/intraday_cache.py first")
    init(a.strategies, a.only, a.cost_scale)
    selfcheck(*prepare(np.load(CACHE / f"{ids[0]}.npz"))[:5])
    print(
        f"self-check passed: no feature reads a later bar. {len(STRATS)} strategies, {len(ids)} stocks, charges {100 * CH:.4f}% + slippage per round trip",
        flush=True,
    )
    acc: dict[str, pd.DataFrame] = {}
    with Pool(a.workers, initializer=init, initargs=(a.strategies, a.only, a.cost_scale)) as p:
        for k, res in enumerate(p.imap_unordered(one_stock, ids, chunksize=4)):
            for sid, d in res.items():
                acc[sid] = d if sid not in acc else acc[sid].add(d, fill_value=0)
            if k % 25 == 0:
                print(f"  {k + 1}/{len(ids)} stocks, {time.time() - t0:.0f}s", flush=True)
    rows = []
    for s in STRATS:
        d = acc.get(s["strategy_id"])
        r = {
            "strategy_id": s["strategy_id"],
            "side": s["side"],
            "description": s["description"],
            "trades": 0,
        }
        if d is not None and d["n"].sum() > 0:
            d = d.sort_index()
            n, net = d["n"].to_numpy(), d["net"].to_numpy()
            m, lo, hi, lo_strict = boot(n, net)
            yr = d.groupby(d.index.year)[["n", "net"]].sum()
            r |= {
                "trades": int(n.sum()),
                "trades_per_day": float(n.sum() / len(d)),
                "gross_pct": 100 * d["gross"].sum() / n.sum(),
                "cost_pct": 100 * d["cost"].sum() / n.sum(),
                "net_pct": 100 * m,
                "ci_lo": 100 * lo,
                "ci_hi": 100 * hi,
                "ci_lo_strict": 100 * lo_strict,
                "win_pct": 100 * d["wins"].sum() / n.sum(),
                "held_min": 5 * d["held"].sum() / n.sum(),
                **{
                    f"x_{k}": 100 * d[f"x_{k}"].sum() / n.sum()
                    for k in ("stop", "target", "signal", "time")
                },
                **{
                    f"net_{y}": (
                        100 * yr.loc[y, "net"] / yr.loc[y, "n"]
                        if y in yr.index and yr.loc[y, "n"] > 0
                        else np.nan
                    )
                    for y in YEARS
                },
            }
        rows.append(r)
    res = pd.DataFrame(rows)
    base = {
        side: res.loc[res.strategy_id == f"BASE_{side}_0930", "net_pct"].iloc[0]
        for side in ("LONG", "SHORT")
        if (res.strategy_id == f"BASE_{side}_0930").any()
    }
    yrs = [f"net_{y}" for y in YEARS]

    def verdict(r: pd.Series) -> str:
        if r["trades"] < 2000 or pd.isna(r.get("ci_lo")):
            return "TOO FEW"
        ok = r["ci_lo"] > 0 and (r[yrs] > 0).sum() >= 4 and r["net_pct"] > base.get(r["side"], -1e9)
        return ("PASS-STRICT" if r["ci_lo_strict"] > 0 else "PASS") if ok else "FAIL"

    res["verdict"] = res.apply(verdict, axis=1)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    res.to_csv(a.out, index=False, float_format="%.4f")
    print(
        f"\n{'strategy':<24}{'side':<6}{'trades':>9}{'/day':>7}{'gross%':>8}{'cost%':>7}{'net%':>8}  {'95% CI':<17}{'win%':>5}{'min':>5}  years 2019..2024  verdict"
    )
    for _, r in res.iterrows():
        if r["trades"] == 0:
            print(f"{r['strategy_id']:<24}{r['side']:<6}{'no trades':>9}")
            continue
        ys = " ".join(f"{r[y]:+.2f}" if pd.notna(r[y]) else "  n/a" for y in yrs)
        print(
            f"{r['strategy_id']:<24}{r['side']:<6}{r['trades']:>9,}{r['trades_per_day']:>7.1f}{r['gross_pct']:>+8.3f}{r['cost_pct']:>7.3f}{r['net_pct']:>+8.3f}  [{r['ci_lo']:+.3f},{r['ci_hi']:+.3f}]  {r['win_pct']:>4.0f}{r['held_min']:>5.0f}  {ys}  {r['verdict']}"
        )
    print(
        "\n",
        res["verdict"].value_counts().to_dict(),
        f"\ntotal {time.time() - t0:.0f}s; written {a.out}",
    )


if __name__ == "__main__":
    main()
