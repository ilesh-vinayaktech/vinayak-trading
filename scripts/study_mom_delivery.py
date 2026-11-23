# ruff: noqa: E731, E741
# ruff: noqa: E501, E741
"""Momentum x delivery composite (2026-11-21): does adding delivery % to 12-1 momentum cut the drawdown without losing the return? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Origin: an 11-agent review of all earlier studies (memory note agent-suggestions-test-2026-11-21). Three agents independently proposed combining the two weak leads (MOM12-1, delivery level); the scratch run found a lead, this script makes it reproducible.
DEV DATA ONLY: bars before 2025-01-01 (config/research_holdout.json). The 2025-26 holdout is NOT read; validation needs ONE frozen configuration, run once, on the owner's decision.
Engine, universe, costs, next-open fills: as study_momentum_deep.py (Rs 10,00,000, liquid = 20d turnover >= Rs 5 cr, outside corporate-action windows, DB charges + slippage at slot size, daily mark-to-market, monthly rebalance, 100-day-average exit).
RULE   score = rank(12-1 return) + rank(60-session delivery %), both ranked among liquid stocks on the rebalance day; stocks in the worst 20% of delivery rank are not eligible; top 20 by score; delivery % = delivery qty / volume summed over 60 sessions.
Reported: BASE (plain momentum), COMPOSITE, DELIVERY>=50% filter; each over 4 rebalance offsets (0/5/10/15 sessions before month-end) x slots 15/20/25 (mean and range of CAGR, mean max drawdown, mean Sharpe); calendar-year returns;
RANDOM picks drawn from the SAME eligible universe with the same slots and exit (--draws seeds) so the universe effect is separated from the ranking effect: the composite must beat that band to count.
HOLDOUT (--holdout --yes): ONE non-confirmatory read of 2025-01-01..2026-11-13 (config/research_holdout.json) for the frozen COMPOSITE (20 slots, offset 0) against BASE momentum, the basket and a random band from its own universe, starting flat on 2025-01-01.
Outside holdout policy v3's batch route (the composite is not a registered strategy and spends no slot), run on the owner's instruction 2026-11-21 as the hold-signal read was; no variant grid is printed, and a marker file makes a second run refuse.
usage: study_mom_delivery.py [--db URL] [--draws 150] | --selftest | --holdout --yes"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import month_end_rows
from study_momentum_deep import held_trades, mom12_1
from study_trend_cross_deep import CAPITAL, END, FIRST, curve_stats, simulate

DELIVERY_FLOOR = 0.2  # worst 20% of delivery rank is not eligible
HOLDOUT_START, HOLDOUT_END = "2025-01-01", "2026-11-13"
MARKER = (
    Path(__file__).resolve().parents[1] / "data/research/baselines/mom_delivery_holdout_read.txt"
)
OFFSETS = (0, 5, 10, 15)
SLOTS = (15, 20, 25)


def rank_rows(a: np.ndarray, eligible: np.ndarray) -> np.ndarray:
    """Row-wise rank percentile among eligible stocks (best = highest, in (0,1]); NaN where not eligible."""
    return pd.DataFrame(np.where(eligible, a, np.nan)).rank(axis=1, pct=True).to_numpy()


def composite_score(mom: np.ndarray, dp: np.ndarray, eligible: np.ndarray) -> np.ndarray:
    """rank(momentum) + rank(delivery %), NaN (not eligible) for the worst DELIVERY_FLOOR of delivery rank and for a stock missing either figure."""
    rd, rm = rank_rows(dp, eligible), rank_rows(mom, eligible)
    return np.where(rd > DELIVERY_FLOOR, rm + rd, np.nan)


def offset_rows(mrows: np.ndarray, k: int, r0: int) -> np.ndarray:
    """Rebalance rows k sessions before each month-end (never before the first signal row r0)."""
    return np.clip(mrows - k, r0, None)


def selftest() -> None:
    rng = np.random.default_rng(3)
    T, S = 6, 50
    mom, dp = rng.normal(size=(T, S)), rng.uniform(0.1, 0.9, (T, S))
    elig = np.ones((T, S), bool)
    elig[:, 45:] = False  # not eligible stocks never score
    sc = composite_score(mom, dp, elig)
    assert np.isnan(sc[:, 45:]).all()
    rd = rank_rows(dp, elig)
    assert np.isnan(sc[rd <= DELIVERY_FLOOR]).all(), "worst delivery rank must be dropped"
    ok = ~np.isnan(sc)
    assert abs(ok.sum() / elig.sum() - (1 - DELIVERY_FLOOR)) < 0.03, "about 80% stay eligible"
    r = rank_rows(mom, elig)
    assert np.allclose(sc[ok], (r + rd)[ok]), "score is the plain rank sum"
    dp2 = dp.copy()
    dp2[0, 0] = np.nan  # missing delivery: the stock is not scored
    assert np.isnan(composite_score(mom, dp2, elig)[0, 0])
    mrows = np.array([10, 30, 50])
    assert (offset_rows(mrows, 5, 8) == [8, 25, 45]).all() and (
        offset_rows(mrows, 0, 8) == mrows
    ).all()
    C = pd.DataFrame(
        100 * np.exp(np.cumsum(rng.normal(0, 0.02, (300, 4)), axis=0))
    )  # causal momentum
    for t in (260, 299):
        assert np.allclose(mom12_1(C.iloc[: t + 1])[t], mom12_1(C)[t], equal_nan=True)
    print("selftest ok: rank sum, worst-delivery drop, missing delivery, offsets, causal momentum")


def main(db: str, draws: int, holdout: bool = False) -> None:
    import psycopg
    import study_common as sc
    from study_common import BARS, Costs

    from algo.research import next_session_features as ns

    end = str(np.datetime64(HOLDOUT_END) + 1) if holdout else END  # exclusive bound
    start = HOLDOUT_START if holdout else FIRST
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8, volume::float8, delivery_qty::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (end,),
        ).fetchall()
        acts = conn.execute(
            "SELECT instrument_id, ex_date, kind, amount::float8 FROM corporate_action WHERE ex_date >= '2018-01-01' AND ex_date < %s",
            (end,),
        ).fetchall()
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "c", "v", "dq"])
    d["d"] = pd.to_datetime(d["d"])
    O, C, V, DQ = (
        d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "c", "v", "dq")
    )
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    T = len(C)
    o, v, c = (x.to_numpy(float) for x in (O, V, C))
    cff = C.ffill().to_numpy(float)
    _, bad = ns.corporate_action_masks(C.index.values, cols, acts)
    liquid = ((C * V).rolling(20, min_periods=15).mean() / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    r0 = int(np.searchsorted(idx, np.datetime64(start)))
    dates = idx[r0:]
    assert holdout or idx[-1] < np.datetime64(END), "holdout must not be read"
    print(
        f"panel {T} sessions x {len(cols)} stocks, {'HOLDOUT' if holdout else 'dev'} data to {idx[-1]}; signals from {idx[r0]}; {sc.describe(costs)}"
    )

    bm = np.full(T, np.nan)  # monthly-rebalanced equal-weight basket of the liquid stocks
    pm, last_m, lvl = pd.DatetimeIndex(idx).to_period("M"), None, 1.0
    for r in range(r0, T):
        if pm[r] != last_m:
            mem, base, last_m, lvl0 = (
                liquid[r - 1] & np.isfinite(cff[r - 1]),
                cff[r - 1],
                pm[r],
                lvl,
            )
        bm[r] = lvl = lvl0 * np.nanmean(cff[r, mem] / base[mem])
    bm = bm[r0:] / bm[r0]
    z = NormalDist().inv_cdf(1 - 0.05 / 15 / 2)
    fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731

    def run(tr: dict[str, np.ndarray], k: int) -> np.ndarray:
        tr = dict(tr)
        sc.ORDER_VALUE = sc.Decimal(CAPITAL / k)
        slip = lambda t: (
            np.minimum(5 + 500 * float(sc.ORDER_VALUE) / np.maximum(t, 1.0), 1000) / 1e4
        )  # noqa: E731
        costs._cache.clear()
        xo_ = np.minimum(tr["xo"], T - 1)
        tr["ec"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "BUY") for a in tr["eo"]]
        ) + slip(fl(o[tr["eo"], tr["j"]] * v[tr["eo"], tr["j"]]))
        tr["xc"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "SELL") for a in xo_]
        ) + slip(fl(o[xo_, tr["j"]] * v[xo_, tr["j"]]))
        eq = simulate(o, cff, tr, k, r0, CAPITAL)["eq"][r0:]
        assert np.isfinite(eq).all(), "NaN equity: an exit has no price"
        return eq / CAPITAL

    mrows = month_end_rows(idx, r0)
    below = (C < C.rolling(100, min_periods=80).mean()).to_numpy()
    mom = mom12_1(C)
    dp60 = (DQ.rolling(60, min_periods=40).sum() / V.rolling(60, min_periods=40).sum()).to_numpy()
    dp20 = (DQ.rolling(20, min_periods=15).sum() / V.rolling(20, min_periods=15).sum()).to_numpy()
    comp = composite_score(mom, dp60, liquid)
    el_comp = liquid & np.isfinite(comp)
    el_50 = liquid & (dp20 >= 0.5)
    book = lambda score, el, k, rows: run(
        held_trades(score, el, o, rows, k, "dma100", below=below), k
    )  # noqa: E731
    pi = pd.DatetimeIndex(dates).to_period("M")
    mo = lambda x: pd.Series(x, index=pi).groupby(level=0).last()  # noqa: E731

    def stats(eq: np.ndarray) -> dict[str, float]:
        s = curve_stats(eq, dates)
        dd = (mo(eq).pct_change() - mo(bm).pct_change()).dropna()
        me, se = dd.mean(), dd.std(ddof=1) / np.sqrt(len(dd))
        return {**s, "ex": me, "lo": me - z * se, "hi": me + z * se}

    def years(eq: np.ndarray) -> str:
        s = pd.Series(eq, index=pd.DatetimeIndex(dates))
        y = s.groupby(s.index.year).last()
        return " ".join(
            f"{a}:{100 * b:+.0f}" for a, b in (y / np.r_[1.0, y.to_numpy()[:-1]] - 1).items()
        )

    sb = stats(bm)
    print(
        f"\nBASKET (equal weight liquid, monthly)  CAGR {100 * sb['cagr']:+.1f}%  Sharpe {sb['sharpe']:.2f}  maxDD {100 * sb['mdd']:.1f}%  years {years(bm)}"
    )
    variants = (
        ("BASE momentum", mom, liquid),
        ("COMPOSITE mom+dp60", comp, el_comp),
        ("MOM + dp20>=50%", mom, el_50),
    )
    if holdout:
        variants = variants[:2]
    print("\n1 HEADLINE (offset 0, 20 slots)")
    for nm, s_, el in variants:
        eq = book(s_, el, 20, mrows)
        s = stats(eq)
        print(
            f"  {nm:20s} CAGR {100 * s['cagr']:+6.1f}%  Sharpe {s['sharpe']:4.2f}  maxDD {100 * s['mdd']:6.1f}%  monthly excess {100 * s['ex']:+5.2f}% [{100 * s['lo']:+5.2f},{100 * s['hi']:+5.2f}]\n{'':23s}years {years(eq)}"
        )
    print(
        "\n2 ROBUSTNESS: 4 rebalance offsets x slots 15/20/25"
        if not holdout
        else "\n(robustness grid skipped on the holdout: nothing to tune on)"
    )
    for nm, s_, el in variants if not holdout else ():
        for k in SLOTS:
            r = np.array(
                [
                    [
                        stats(book(s_, el, k, offset_rows(mrows, off, r0)))[m]
                        for m in ("cagr", "mdd", "sharpe")
                    ]
                    for off in OFFSETS
                ]
            )
            print(
                f"  {nm:20s} N={k}: CAGR mean {100 * r[:, 0].mean():+5.1f}% [{100 * r[:, 0].min():+.0f},{100 * r[:, 0].max():+.0f}]  maxDD mean {100 * r[:, 1].mean():.0f}% worst {100 * r[:, 1].min():.0f}%  Sharpe mean {r[:, 2].mean():.2f}"
            )
    print(
        f"\n3 RANDOM picks from the SAME eligible universe, 20 slots, 100-day exit, {draws} draws (separates the universe from the ranking)"
    )
    for nm, s_, el in variants[1:]:
        st = stats(book(s_, el, 20, mrows))
        rs = [
            stats(book(np.random.default_rng(k).random(mom.shape), el, 20, mrows))
            for k in range(draws)
        ]
        cg, sh, dd = (np.array([x[m] for x in rs]) for m in ("cagr", "sharpe", "mdd"))
        print(
            f"  {nm:20s} strategy CAGR {100 * st['cagr']:+.1f}% Sharpe {st['sharpe']:.2f} | random CAGR p5 {100 * np.percentile(cg, 5):+.1f} med {100 * np.median(cg):+.1f} p95 {100 * np.percentile(cg, 95):+.1f}; Sharpe med {np.median(sh):.2f} p95 {np.percentile(sh, 95):.2f}; maxDD med {100 * np.median(dd):.0f}% | above {100 * np.mean(cg < st['cagr']):.0f}% of draws on CAGR, {100 * np.mean(sh < st['sharpe']):.0f}% on Sharpe"
        )
    print(
        "\nread: all variants share ONE development period: a lead for ONE frozen run on 2025-26, not a result. The composite counts only if it beats the random band drawn from its own universe."
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=150)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    if a.holdout and not a.yes:
        sys.exit("error: --holdout reads 2025-01-01..2026-11-13 ONCE; pass --yes")
    if a.holdout and MARKER.exists():
        sys.exit(
            f"error: the holdout was already read ({MARKER.read_text().strip()}); it is not repeated"
        )
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    elif a.holdout:
        MARKER.write_text(
            f"read started {__import__('datetime').datetime.now().isoformat(timespec='seconds')} frozen composite 20 slots offset 0 dma100\n"
        )  # written BEFORE the read: a crash still counts as a read
        main(a.db, a.draws, holdout=True)
    else:
        main(a.db, a.draws)
