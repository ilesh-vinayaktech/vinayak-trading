# ruff: noqa: E501, E741
"""Rise odds as a basket TILT (2026-11-22): does weighting a broad basket by the 5-session scores beat the same basket without the scores, after the trading it causes? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
Why: the 5-day-hold slot portfolio (study_rise_odds_portfolio.py) paid ~49 round trips a year and was not separable from the basket. A weighted basket trades only the weight CHANGES.
DEV ONLY: scores of 2021-01-01 .. 2024-12-31 made by the in-script yearly walk-forward of study_rise_odds_portfolio.py (--walkforward-from 2021, cached), bars before 2025-01-01 (config/research_holdout.json). The holdout is NOT read.
Mechanics: every 5 sessions (a 'week'), after the close of day t the scores are known; at open[t+1] the portfolio is rebalanced to target weights over the stocks that are scored and have an open that day; between rebalances shares are fixed (weights drift); idle cash earns 0.
Cost: 0.2015% of the traded value per side (half the DB round trip of 0.403%, as the other studies use) on |value bought| and |value sold|; also run at 2x. Only weight changes are traded, so a stock that stays in the basket costs nothing.
Variants (frozen, no others): EW all scored stocks equal weight (the same-cost benchmark, weekly) | A weight proportional to pct | B top 20% (pct >= 80) equal weight | C top 5% (pct >= 95) equal weight | D top 5% with a buffer: keep a held stock while pct >= 80, add only stocks with pct >= 95.
Reference: EWM = the equal-weight basket rebalanced monthly (month-end rows), same cost.
Phases: the rebalance rows start k = 0..4 sessions after the first scored day (five weekly phases); every number is reported per phase and the MEDIAN across phases counts, not the best (a single start date was shown to move a slot portfolio from +28% to +60% CAGR).
Reading (frozen): a variant PASSES only if, against the EW benchmark of the SAME phase and cost, (a) its CAGR is higher in >= 4 of the 5 phases AND its median CAGR is higher, and (b) the monthly excess vs EW has a CI lower bound > 0 in >= 3 of the 5 phases (98.75% CI, 4 variants). Reported too: Sharpe, max drawdown, turnover/year, calendar-year returns (median over phases, 2022 especially), and the same at 2x cost.
usage: study_rise_odds_tilt.py --cache FILE [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import monthly_excess
from study_trend_cross_deep import curve_stats

END, STEP, SIDE_COST = "2025-01-01", 5, 0.002015
VARIANTS = ("EW", "A", "B", "C", "D")


def target(kind: str, pct: np.ndarray, elig: np.ndarray, held: np.ndarray) -> np.ndarray:
    """Target weights (sum 1 over the chosen stocks, 0 elsewhere) of one variant from the day's scores `pct` over the eligible stocks; `held` = the stocks held now (for the buffer)."""
    ok = elig & np.isfinite(pct)
    if kind == "EW":
        pick = ok
    elif kind == "A":
        w = np.where(ok, pct, 0.0)
        return w / w.sum() if w.sum() > 0 else w
    elif kind == "B":
        pick = ok & (pct >= 80)
    elif kind == "C":
        pick = ok & (pct >= 95)
    else:  # D
        pick = ok & ((held & (pct >= 80)) | (pct >= 95))
    return pick / pick.sum() if pick.sum() > 0 else pick.astype(float)


def simulate_basket(
    kind: str,
    pct: np.ndarray,
    o: np.ndarray,
    cff: np.ndarray,
    rebal: np.ndarray,
    r0: int,
    side: float,
) -> dict:
    """Equity curve (start 1.0 at r0) of one variant: decide at the close of a rebalance row t, trade at open[t+1]."""
    T, S = o.shape
    shares, cash, eq, traded = np.zeros(S), 1.0, np.full(T, np.nan), 0.0
    pend: tuple[int, np.ndarray] | None = None
    rset = set(int(x) for x in rebal)
    for r in range(r0, T):
        if pend is not None and pend[0] == r:
            w = pend[1]
            can = np.isfinite(o[r])
            po = np.where(can, o[r], np.where(shares > 0, cff[max(r - 1, 0)], 1.0))
            V = cash + float(np.sum(np.where(shares > 0, shares * po, 0.0)))
            stuck = float(
                np.sum(np.where(~can & (shares > 0), shares * po, 0.0))
            )  # held but no open today: left alone
            w = np.where(can, w, 0.0)
            w = w / w.sum() if w.sum() > 0 else w
            inv = V - stuck
            dv0 = np.where(can, w * inv - shares * po, 0.0)
            inv -= side * float(
                np.abs(dv0).sum()
            )  # the cost of getting there comes out of the invested amount
            tv = w * inv
            dv = np.where(can, tv - shares * po, 0.0)
            shares = np.where(can, tv / po, shares)
            cost = side * float(np.abs(dv).sum())
            traded += float(np.abs(dv).sum())
            cash = V - float(np.sum(np.where(shares > 0, shares * po, 0.0))) - cost
            pend = None
        eq[r] = cash + float(np.sum(np.where(shares > 0, shares * cff[r], 0.0)))
        if r in rset and r + 1 < T:
            held = shares > 0
            elig = np.isfinite(pct[r]) & np.isfinite(o[r + 1])
            pend = (r + 1, target(kind, pct[r], elig, held))
    yrs = (T - r0) / 252
    return {"eq": eq[r0:], "turnover": traded / 2 / yrs / float(np.nanmean(eq[r0:]))}


def selftest() -> None:
    rng = np.random.default_rng(6)
    T, S = 80, 12
    pct = rng.uniform(0, 100, (T, S))
    flat = np.full((T, S), 50.0)
    rebal = np.arange(0, T - 1, STEP)
    for k in VARIANTS:
        r = simulate_basket(k, pct, flat, flat, rebal, 0, 0.0)
        assert abs(r["eq"][-1] - 1.0) < 1e-9, f"{k}: flat prices, zero cost -> equity unchanged"
        assert simulate_basket(k, pct, flat, flat, rebal, 0, 0.002)["eq"][-1] < 1.0, (
            f"{k}: cost lowers equity"
        )
    held = np.zeros(S, bool)
    held[3] = True
    p = np.full(S, 50.0)
    p[3], p[5] = 85.0, 97.0
    w = target("D", p, np.ones(S, bool), held)
    assert abs(w.sum() - 1) < 1e-12 and w[3] > 0 and w[5] > 0 and (w > 0).sum() == 2, (
        "buffer keeps the held 85 and adds the 97"
    )
    assert abs(target("A", p, np.ones(S, bool), held).sum() - 1) < 1e-12
    up = 100 * np.cumprod(
        np.full((T, S), 1.01), axis=0
    )  # every stock +1% a day, no cost: equity follows
    assert (
        abs(simulate_basket("EW", pct, up, up, rebal, 0, 0.0)["eq"][-1] - up[-1, 0] / up[1, 0])
        < 0.05
    )
    print(
        "selftest ok: flat world keeps equity, cost lowers it, buffer and linear weights as specified"
    )


def main(db: str, cache: str) -> None:
    import psycopg
    from study_common import BARS

    sco = pd.read_pickle(cache)
    sco["day"] = pd.to_datetime(sco["day"])
    with psycopg.connect(db) as conn:
        b = pd.DataFrame(
            conn.execute(
                "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8"
                f" FROM {BARS} WHERE source='kite' AND ts >= '2020-10-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
                (END,),
            ).fetchall(),
            columns=["iid", "d", "o", "c"],
        )
    b["d"] = pd.to_datetime(b["d"])
    O, C = (b.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "c"))
    idx, T = O.index.values.astype("datetime64[D]"), len(O)
    o, cff = O.to_numpy(float), C.ffill().to_numpy(float)
    row, col = {d: i for i, d in enumerate(O.index)}, {j: k for k, j in enumerate(O.columns)}
    sco["i"], sco["j"] = sco["day"].map(row), sco["iid"].map(col)
    sco = sco.dropna(subset=["i", "j"])
    pct = np.full((T, len(col)), np.nan)
    pct[sco["i"].astype(int), sco["j"].astype(int)] = sco["pct"]
    r0 = int(np.nonzero(np.isfinite(pct).any(axis=1))[0][0])
    print(
        f"panel {T} sessions x {len(col)} stocks; scores {int(np.isfinite(pct).sum()):,} from {idx[r0]} to {idx[-1]} (dev only); cost {100 * SIDE_COST:.4f}% per side"
    )
    pm = pd.DatetimeIndex(idx).to_period("M")
    monthly = np.nonzero(pm[1:] != pm[:-1])[0]
    monthly = monthly[monthly >= r0]
    z = NormalDist().inv_cdf(1 - 0.05 / 4 / 2)
    years = pd.DatetimeIndex(idx[r0:]).year
    dates = idx[r0:]

    def yr(eq: np.ndarray) -> dict[int, float]:
        out, prev = {}, 1.0
        for y in sorted(set(years)):
            last = float(eq[years == y][-1])
            out[int(y)], prev = last / prev - 1, last
        return out

    # the cadence the product ships (added after the study, before the build): decide at the close of the FIRST session of each ISO week, trade the next open
    wk = pd.DatetimeIndex(idx).isocalendar()
    wkkey = np.asarray(wk.year) * 100 + np.asarray(wk.week)
    cal = np.nonzero(wkkey[1:] != wkkey[:-1])[0] + 1
    cal = cal[cal >= r0]
    for mult in (1, 2):
        sims = {v: simulate_basket(v, pct, o, cff, cal, r0, SIDE_COST * mult) for v in ("EW", "D")}
        st = {v: curve_stats(r["eq"], dates) for v, r in sims.items()}
        exw = monthly_excess(sims["D"]["eq"], sims["EW"]["eq"], dates, z)
        print(
            f"CALENDAR WEEK cadence ({len(cal)} decisions), cost {mult}x: D CAGR {100 * st['D']['cagr']:+.1f}% Sharpe {st['D']['sharpe']:.2f} maxDD {100 * st['D']['mdd']:.1f}% turnover {sims['D']['turnover']:.1f}x/yr | "
            f"EW CAGR {100 * st['EW']['cagr']:+.1f}% Sharpe {st['EW']['sharpe']:.2f} | D monthly excess {100 * exw[0]:+.2f}% [{100 * exw[1]:+.2f},{100 * exw[2]:+.2f}]"
        )
    for mult in (1, 2):
        side = SIDE_COST * mult
        res: dict[str, list[dict]] = {k: [] for k in (*VARIANTS, "EWM")}
        for k in range(STEP):
            rebal = np.arange(r0 + k, T - 1, STEP)
            runs = {v: simulate_basket(v, pct, o, cff, rebal, r0, side) for v in VARIANTS}
            runs["EWM"] = simulate_basket("EW", pct, o, cff, monthly, r0, side)
            for v, r in runs.items():
                st = curve_stats(r["eq"], dates)
                ex = monthly_excess(r["eq"], runs["EW"]["eq"], dates, z)
                res[v].append(
                    {
                        "cagr": st["cagr"],
                        "sharpe": st["sharpe"],
                        "mdd": st["mdd"],
                        "turn": r["turnover"],
                        "ex": ex,
                        "yr": yr(r["eq"]),
                    }
                )
        print(
            f"\n=== cost {100 * side:.3f}% per side ({mult}x), five weekly phases; vs the EW basket of the same phase"
        )
        for v, rs in res.items():
            cg = [x["cagr"] for x in rs]
            ewc = [x["cagr"] for x in res["EW"]]
            beat = sum(a > b for a, b in zip(cg, ewc, strict=True))
            ci = sum(x["ex"][1] > 0 for x in rs)
            y22 = np.median([x["yr"][2022] for x in rs])
            ywin = {y: np.median([x["yr"][y] for x in rs]) for y in (2021, 2022, 2023, 2024)}
            ok = v not in ("EW", "EWM") and beat >= 4 and np.median(cg) > np.median(ewc) and ci >= 3
            print(
                f"  {v:3s} CAGR phases {' '.join(f'{100 * c:+5.1f}' for c in cg)} | median {100 * np.median(cg):+.1f}%  Sharpe {np.median([x['sharpe'] for x in rs]):.2f}  maxDD {100 * np.median([x['mdd'] for x in rs]):.1f}%  turnover {np.median([x['turn'] for x in rs]):.1f}x/yr | "
                f"beats EW in {beat}/5, CI>0 in {ci}/5 | years {' '.join(f'{y}:{100 * w:+.0f}%' for y, w in ywin.items())} (2022 {100 * y22:+.1f}%)"
                + (f" -> {'PASS (a lead)' if ok else 'FAIL'}" if v not in ("EW", "EWM") else "")
            )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument(
        "--cache",
        help="pickle of the walk-forward scores (day, iid, pct, prob) made by study_rise_odds_portfolio.py --walkforward-from 2021 --scores-cache",
    )
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db or not a.cache:
        sys.exit("error: pass --db (or ALGO_DB_URL) and --cache")
    else:
        main(a.db, a.cache)
