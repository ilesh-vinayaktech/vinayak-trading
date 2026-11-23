# ruff: noqa: E501
"""Does an industry's recent relative strength predict its next month? (2026-11-23.) RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
DEV DATA ONLY: bars before 2025-01-01 are judged; the 2025-26 holdout is NOT read.
Question (owner's list item 5): rotate into the strongest industries, or is a strong industry just as likely to lag next month?
Universe: liquid stocks (20-session median traded value >= Rs 5 crore) that have an NSE industry (20 groups, from `instrument_sector`). Month-end signal at close t; entered at the close of t+1,
left at the close of the next month's t+1 (one session of delay, no lookahead). Industry signal = median return of its eligible stocks over L sessions, L in 21, 63, 126.
  PRIMARY (chosen now, before any number is seen): L = 63, hold the stocks of the top K = 3 industries, equal weight per stock. Other L are sensitivity only.
Measures: (a) rank IC across industries (signal vs the industry's next-month mean return) per month, and the same at stock level (the stock's industry signal vs the stock's return over the basket);
(b) top-K and bottom-K portfolios against the equal-weight basket of all eligible stocks, gross and net (0.40% round trip on every name replaced), vs DRAWS random K-industry draws per month.
FROZEN READING: PASS only if for the PRIMARY (all four): industry rank IC > 0 with t >= 2; top-K net mean monthly excess > 0 and above the 95th percentile of the random draws; net excess positive in at
least 4 of the 5 years 2020-2024; top-K beats bottom-K. A sensitivity L that passes while the primary fails is a lead only. Anything else is FAIL.
KNOWN BIAS (stated, not fixable here): the industry list is ONE snapshot (2026-11-10) of today's Nifty 500, applied to 2019-2024: stocks that left the index are unclassified and absent (survivorship),
and a stock's industry is today's. Both flatter any sector idea. usage: study_sector_rotation.py [--db URL] [--draws 2000] | --selftest"""

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_common as sc

FROM, LAST = date(2018, 6, 1), date(2024, 12, 31)
FIRST_SIGNAL = np.datetime64("2019-10-15")
LOOKS, PRIMARY, K = (21, 63, 126), 63, 3
MIN_STOCKS, MIN_TURNOVER, ROUND_TRIP = 8, 5e7, 0.004


@dataclass
class Month:
    day: np.datetime64
    signal: dict[str, float]  # industry -> median L-session return
    members: dict[str, list[int]]  # industry -> eligible stocks with a forward return
    fwd: dict[int, float]  # stock -> return from the next close to the next month's next close


def month_rows(idx: np.ndarray) -> np.ndarray:
    pm = pd.DatetimeIndex(idx).to_period("M")
    return np.nonzero(pm[1:] != pm[:-1])[0]


def spearman(a: list[float], b: list[float]) -> float:
    if len(a) < 3:
        return float("nan")
    return float(np.corrcoef(pd.Series(a).rank(), pd.Series(b).rank())[0, 1])


def t_stat(x: list[float]) -> float:
    v = np.array([i for i in x if np.isfinite(i)])
    return (
        float(v.mean() / (v.std(ddof=1) / np.sqrt(len(v))))
        if len(v) > 2 and v.std() > 0
        else float("nan")
    )


def basket(m: Month) -> float:
    return float(np.mean(list(m.fwd.values())))


def pick(m: Month, k: int, top: bool = True) -> list[str]:
    return sorted(m.signal, key=lambda g: m.signal[g], reverse=top)[:k]


def held(m: Month, groups: list[str]) -> set[int]:
    return {j for g in groups for j in m.members[g]}


def ret(m: Month, names: set[int]) -> float:
    return float(np.mean([m.fwd[j] for j in names]))


def series(months: list[Month], chooser) -> tuple[list[float], list[float]]:  # type: ignore[no-untyped-def]
    """Monthly gross and net excess over the basket of the portfolio that `chooser(month, index)` holds."""
    gross, net, prev = [], [], set()
    for i, m in enumerate(months):
        names = held(m, chooser(m, i))
        g = ret(m, names) - basket(m)
        turn = len(names - prev) / len(names)
        gross.append(g)
        net.append(g - turn * ROUND_TRIP)
        prev = names
    return gross, net


def evaluate(months: list[Month], k: int, draws: int, seed: int = 0) -> dict[str, object]:
    ic_ind, ic_stock = [], []
    for m in months:
        gs = list(m.signal)
        ic_ind.append(spearman([m.signal[g] for g in gs], [ret(m, set(m.members[g])) for g in gs]))
        sig, out, b = [], [], basket(m)
        for g in gs:
            for j in m.members[g]:
                sig.append(m.signal[g])
                out.append(m.fwd[j] - b)
        ic_stock.append(spearman(sig, out))
    g_top, n_top = series(months, lambda m, i: pick(m, k, True))
    _, n_bot = series(months, lambda m, i: pick(m, k, False))
    rng = np.random.default_rng(seed)
    rand, rand_g = np.empty(draws), np.empty(draws)
    for d in range(draws):
        g, n = series(months, lambda m, i: list(rng.choice(list(m.signal), size=k, replace=False)))
        rand[d], rand_g[d] = np.mean(n), np.mean(g)
    years = (
        pd.Series(n_top, index=pd.DatetimeIndex([m.day for m in months]).year)
        .groupby(level=0)
        .mean()
    )
    return {
        "ic_ind": float(np.nanmean(ic_ind)), "ic_ind_t": t_stat(ic_ind), "ic_ind_pos": float(np.nanmean(np.array(ic_ind) > 0)),
        "ic_stock": float(np.nanmean(ic_stock)), "ic_stock_t": t_stat(ic_stock),
        "top_gross": float(np.mean(g_top)), "top_net": float(np.mean(n_top)), "top_net_t": t_stat(n_top),
        "bot_net": float(np.mean(n_bot)), "pctile": float((rand < np.mean(n_top)).mean() * 100), "rand_median": float(np.median(rand)),
        "pctile_gross": float((rand_g < np.mean(g_top)).mean() * 100), "rand_gross_median": float(np.median(rand_g)),  # diagnostic added after the first run: random draws churn fully, so the net comparison flatters a low-turnover rule
        "years": {int(y): float(v) for y, v in years.items()}, "n": len(months),
    }  # fmt: skip


def verdict(r: dict[str, object]) -> tuple[bool, list[str]]:
    yrs = {y: v for y, v in r["years"].items() if 2020 <= y <= 2024}  # type: ignore[attr-defined]
    checks = {
        "industry IC > 0, t >= 2": r["ic_ind"] > 0 and r["ic_ind_t"] >= 2,  # type: ignore[operator]
        "top-K net excess > 0 and above random p95": r["top_net"] > 0 and r["pctile"] >= 95,  # type: ignore[operator]
        "net excess > 0 in >= 4 of 5 years 2020-24": sum(v > 0 for v in yrs.values()) >= 4,
        "top-K beats bottom-K": r["top_net"] > r["bot_net"],  # type: ignore[operator]
    }
    return all(checks.values()), [f"{'ok  ' if v else 'FAIL'} {k}" for k, v in checks.items()]


def build_months(  # type: ignore[no-untyped-def]
    p,
    sector_of: dict[int, str],
    look: int,
    *,
    allowed=None,
    first=None,
    last=None,
) -> list[Month]:
    """`allowed(day)` (optional): the instrument ids that may be in the study on that signal day (point-in-time membership); `first` / `last` bound the signal days. The defaults are the original study."""
    C = p.close.to_numpy().astype("float64")
    cols = [int(c) for c in p.close.columns]
    turnover = (p.close * p.volume).rolling(20).median().to_numpy()
    idx = np.array(p.close.index, dtype="datetime64[D]")
    ind = [sector_of.get(c) for c in cols]
    rows = [
        int(t)
        for t in month_rows(idx)
        if idx[t] >= (first if first is not None else FIRST_SIGNAL)
        and (last is None or idx[t] <= last)
    ]
    out = []
    for n, t in enumerate(rows[:-1]):
        e, x = t + 1, rows[n + 1] + 1
        if x >= len(idx) or t - look < 0:
            continue
        sig: dict[str, list[float]] = {}
        mem: dict[str, list[int]] = {}
        fwd: dict[int, float] = {}
        ok_ids = allowed(idx[t]) if allowed is not None else None
        for j, g in enumerate(ind):
            if (
                g is None
                or (ok_ids is not None and cols[j] not in ok_ids)
                or not (turnover[t, j] >= MIN_TURNOVER)
                or not np.isfinite(C[t, j])
                or not np.isfinite(C[t - look, j])
                or not np.isfinite(C[e, j])
                or not np.isfinite(C[x, j])
            ):
                continue
            sig.setdefault(g, []).append(C[t, j] / C[t - look, j] - 1)
            mem.setdefault(g, []).append(cols[j])
            fwd[cols[j]] = C[x, j] / C[e, j] - 1
        keep = [g for g in sig if len(sig[g]) >= MIN_STOCKS]
        if len(keep) > K + 1:
            out.append(
                Month(
                    idx[t],
                    {g: float(np.median(sig[g])) for g in keep},
                    {g: mem[g] for g in keep},
                    {j: fwd[j] for g in keep for j in mem[g]},
                )
            )
    return out


def fake(lift: float, n_months: int = 60, seed: int = 1) -> list[Month]:
    """12 industries x 10 stocks; next-month return = lift * signal + noise. lift 0 = no information."""
    rng = np.random.default_rng(seed)
    out = []
    for k in range(n_months):
        sig = {f"g{i}": float(rng.normal(0, 0.05)) for i in range(12)}
        mem = {g: list(range(i * 10, i * 10 + 10)) for i, g in enumerate(sig)}
        fwd = {j: lift * sig[g] + float(rng.normal(0, 0.03)) for g in sig for j in mem[g]}
        out.append(Month(np.datetime64(f"{2020 + k // 12}-{k % 12 + 1:02d}-28"), sig, mem, fwd))
    return out


def selftest() -> None:
    good = evaluate(fake(0.8), 3, 200)
    assert (
        good["ic_ind"] > 0.3
        and good["ic_ind_t"] > 4
        and good["top_net"] > good["bot_net"]
        and good["pctile"] > 95
    ), good
    assert verdict(good)[0], verdict(good)
    none = evaluate(fake(0.0), 3, 200)
    assert abs(none["ic_ind"]) < 0.1 and not verdict(none)[0], none
    m = fake(0.0, 2)
    assert (
        abs(basket(m[0]) - float(np.mean(list(m[0].fwd.values())))) < 1e-12
        and len(held(m[0], pick(m[0], 3))) == 30
    )
    print("selftest ok: planted industry momentum is found and passes; no information fails")


def main(db: str, draws: int) -> None:
    import psycopg

    from algo.data import sectors as sd
    from algo.market import rise_odds as ro

    with psycopg.connect(db) as conn:
        sc.use_kite_panel(ro)
        p = ro.load_panel(conn, FROM, LAST)
        sector_of = sd.sectors_on(conn, date(2026, 11, 23))
    print(
        f"panel {p.close.shape}; {len(set(sector_of.values()))} industries, {len(sector_of)} classified stocks; dev data to {LAST}\n"
    )
    for look in LOOKS:
        months = build_months(p, sector_of, look)
        r = evaluate(months, K, draws)
        tag = "PRIMARY" if look == PRIMARY else "sensitivity"
        print(f"--- L={look} sessions ({tag}), top {K} industries, {r['n']} months")
        print(
            f"  industry rank IC {r['ic_ind']:+.3f} (t {r['ic_ind_t']:+.2f}, positive in {100 * r['ic_ind_pos']:.0f}% of months); stock-level IC {r['ic_stock']:+.3f} (t {r['ic_stock_t']:+.2f})"
        )
        print(
            f"  top-K monthly excess vs basket: gross {100 * r['top_gross']:+.2f}%, net {100 * r['top_net']:+.2f}% (t {r['top_net_t']:+.2f}); bottom-K net {100 * r['bot_net']:+.2f}%"
        )
        print(
            f"  random {K}-industry draws: median net {100 * r['rand_median']:+.2f}%, top-K sits at percentile {r['pctile']:.0f}; gross vs gross: random median {100 * r['rand_gross_median']:+.2f}%, percentile {r['pctile_gross']:.0f}"
        )
        print(
            "  net excess by year: "
            + ", ".join(f"{y} {100 * v:+.2f}%" for y, v in r["years"].items())
        )  # type: ignore[attr-defined]
        if look == PRIMARY:
            ok, lines = verdict(r)
            print(
                "  " + "\n  ".join(lines) + f"\n  VERDICT (frozen rule): {'PASS' if ok else 'FAIL'}"
            )
        print()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL", ""))
    ap.add_argument("--draws", type=int, default=2000)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    selftest() if a.selftest else main(a.db, a.draws)
