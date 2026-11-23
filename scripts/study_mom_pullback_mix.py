# ruff: noqa: E501, E741
"""Momentum + pullback mix (2026-11-21): do the two rules, which won in different years, make a better portfolio together? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Lead from the regime study: momentum beat the equal-weight index in 2020/21 and 2024 and lost in 2022/23; the pullback rule was the mirror (lost 2020/21, won 2022-24). One period, many looks: this is the test, not a result.
DEV DATA ONLY (before 2025-01-01, asserted). Engine, universe, costs, next-open fills, idle cash earns 0: as study_entry_exit_matrix.py. Every entry needs the stock liquid and above its 100-day average; every position is sold at the open after a close under the 100-day average (max 250 sessions).
SLEEVES   MOM       the 40 best by 12-1 momentum at each month-end, taken best first
          PULLBACK  EMA50<=close<=EMA20, EMA20>EMA50, 5-10% under the 60-session high, RSI14<50, first day of a run; taken in RANDOM order (20 draws, medians and the 5th-95th band; the order is not chosen)
PORTFOLIOS (4, every extra variant is another try on the same data)
          P1 MOM alone (Rs 10,00,000, 20 slots) | P2 PULLBACK alone (same) | P3 50/50 (Rs 5,00,000 and 10 slots per sleeve) | P4 70/30 momentum/pullback (Rs 7,00,000 / 14 slots and Rs 3,00,000 / 6 slots)
          sleeves are never rebalanced against each other; the order value stays Rs 50,000 in every sleeve so slippage is identical.
BENCHMARK the NIFTY500 EQUAL WEIGHT index (price); regime = UP/MIXED/DOWN from that index vs its 200-day average at the prior close (study_vote_combo.regime_labels).
PRE-REGISTERED RULE: a mix (P3 or P4) is called BETTER than momentum alone only if ALL hold: (a) median Sharpe above P1's; (b) max drawdown smaller (less negative) than P1's; (c) its annualised excess over the index is positive in BOTH halves (2019-11..2022-06, 2022-07..2024-12). Otherwise: not better.
Also reported: daily-return correlation of the two sleeves (overall and by regime), per-year and per-regime excess over the index, monthly excess with a 4-look interval, half-by-half Sharpe.
usage: study_mom_pullback_mix.py [--db URL] [--draws 20] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import month_end_rows, monthly_excess
from study_entry_exit_matrix import MAXHOLD, N_SLOTS, SPLIT, monthly_pick, next_true, sharpe
from study_momentum_deep import mom12_1
from study_trend_cross_deep import CAPITAL, END, FIRST, _first_of_run, curve_stats, simulate
from study_vote_combo import ann, regime_labels

K = 40
PORTS = {"P1 MOM alone": 1.0, "P2 PULLBACK alone": 0.0, "P3 50/50": 0.5, "P4 70/30": 0.7}


def mix_curve(mom: np.ndarray, pull: np.ndarray, w: float) -> np.ndarray:
    """Equity of two never-rebalanced sleeves, each normalised to 1 at the start, with initial weight w in the first."""
    return w * mom + (1 - w) * pull


def selftest() -> None:
    a, b = np.array([1.0, 1.1, 1.2]), np.array([1.0, 0.9, 0.8])
    assert (
        np.allclose(mix_curve(a, b, 0.5), [1.0, 1.0, 1.0])
        and np.allclose(mix_curve(a, b, 1.0), a)
        and np.allclose(mix_curve(a, b, 0.0), b)
    )
    assert np.allclose(mix_curve(a, b, 0.7), [1.0, 1.04, 1.08])
    print("selftest ok: never-rebalanced sleeve mix")


def main(db: str, draws: int) -> None:
    import psycopg
    import study_common as sc
    from study_common import BARS, Costs

    from algo.research import next_session_features as ns

    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (END,),
        ).fetchall()
        acts = conn.execute(
            "SELECT instrument_id, ex_date, kind, amount::float8 FROM corporate_action WHERE ex_date >= '2018-01-01' AND ex_date < %s",
            (END,),
        ).fetchall()
        costs = Costs(conn)
        nix = conn.execute(
            "SELECT trade_date, close::float8 FROM index_bar_1d WHERE symbol='NIFTY500 EQUAL WEIGHT' AND trade_date >= '2017-01-01' AND trade_date < %s ORDER BY trade_date",
            (END,),
        ).fetchall()
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    d["d"] = pd.to_datetime(d["d"])
    O, H, L, C, V = (
        d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
    )
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    T = len(C)
    o, c, v = (x.to_numpy(float) for x in (O, C, V))
    cff = C.ffill().to_numpy(float)
    _, bad = ns.corporate_action_masks(C.index.values, cols, acts)
    liquid = ((C * V).rolling(20, min_periods=15).mean() / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    r0 = int(np.searchsorted(idx, np.datetime64(FIRST)))
    dates = idx[r0:]
    assert idx[-1] < np.datetime64(END), "holdout must not be read"
    split = int(np.searchsorted(dates, np.datetime64(SPLIT)))
    print(
        f"panel {T} sessions x {len(cols)} stocks, dev data to {idx[-1]}; signals from {idx[r0]}, halves split at {SPLIT}; {sc.describe(costs)}"
    )

    sma100 = C.rolling(100, min_periods=80).mean()
    ema20, ema50 = (C.ewm(span=n, adjust=False).mean() for n in (20, 50))
    d1 = C.diff()
    rsi = 100 - 100 / (
        1
        + d1.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        / (-d1.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    )
    U = liquid & (C > sma100).to_numpy()
    mom = mom12_1(C)
    mrows = month_end_rows(idx, r0)
    hi60 = C.rolling(60, min_periods=50).max()
    pull = (
        (C >= ema50)
        & (C <= ema20)
        & (ema20 > ema50)
        & (C <= 0.95 * hi60)
        & (C >= 0.90 * hi60)
        & (rsi < 50)
    ).to_numpy()
    f = _first_of_run(pd.DataFrame(pull & U)) & U
    f[:r0] = False
    cand = {"MOM": monthly_pick(mom, U, mrows, K), "PULLBACK": np.nonzero(f)}
    print("candidates:", {k: len(x[0]) for k, x in cand.items()}, flush=True)
    nb = next_true((C < sma100).to_numpy())

    sc.ORDER_VALUE = sc.Decimal(CAPITAL / N_SLOTS)
    ov = float(sc.ORDER_VALUE)
    chg_b = np.array([costs.charges(pd.Timestamp(idx[r]).date(), "BUY") for r in range(T)])
    chg_s = np.array([costs.charges(pd.Timestamp(idx[r]).date(), "SELL") for r in range(T)])
    fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731
    slip = lambda t: np.minimum(5 + 500 * ov / np.maximum(t, 1.0), 1000) / 1e4  # noqa: E731

    def trades(name: str) -> dict[str, np.ndarray]:
        t_, j_ = cand[name]
        keep = (t_ + 1 < T) & np.isfinite(o[np.minimum(t_ + 1, T - 1), j_])
        t_, j_ = t_[keep], j_[keep]
        eo = t_ + 1
        xo = np.minimum(np.minimum(nb[np.minimum(eo, T - 1), j_], eo + MAXHOLD) + 1, T)
        for _ in range(5):
            gap = (xo < T) & ~np.isfinite(o[np.minimum(xo, T - 1), j_])
            xo = np.where(gap, xo + 1, xo)
        k = (xo >= T) | np.isfinite(o[np.minimum(xo, T - 1), j_])
        t_, j_, eo, xo = t_[k], j_[k], eo[k], np.minimum(xo[k], T)
        xo_ = np.minimum(xo, T - 1)
        return {"t": t_, "j": j_, "eo": eo, "xo": xo, "rank": np.zeros(len(t_)), "ec": chg_b[eo] + slip(fl(o[eo, j_] * v[eo, j_])), "xc": chg_s[xo_] + slip(fl(o[xo_, j_] * v[xo_, j_]))}  # fmt: skip

    base = {k: trades(k) for k in cand}

    def sleeve(name: str, slots: int, capital: float, draw: int) -> tuple[np.ndarray, float]:
        tt = dict(base[name])
        tt["rank"] = (
            mom[tt["t"], tt["j"]]
            if name == "MOM"
            else np.random.default_rng(draw + 1).random(len(tt["t"]))
        )
        res = simulate(o, cff, tt, slots, r0, capital)
        eq = res["eq"][r0:] / capital
        assert np.isfinite(eq).all(), f"NaN equity in sleeve {name}"
        return eq, float(np.nanmean(res["exposure"][r0:]))

    # ---- sleeves: full-size (20 slots / Rs 10L), 50/50 sleeves (10 / 5L) and 70/30 sleeves (14 / 7L and 6 / 3L)
    SZ = {
        "full": (20, CAPITAL),
        "w50": (10, CAPITAL / 2),
        "w70": (14, 0.7 * CAPITAL),
        "w30": (6, 0.3 * CAPITAL),
    }
    mom_c = {k: sleeve("MOM", *SZ[k], 0) for k in SZ}
    pull_c = {k: [sleeve("PULLBACK", *SZ[k], dr) for dr in range(draws)] for k in SZ}
    print("  sleeves done", flush=True)

    # ---- benchmark and regimes
    ix = pd.Series({pd.Timestamp(a): b for a, b in nix})
    bi = ix.reindex(pd.DatetimeIndex(dates), method="ffill").to_numpy()
    bench = bi / bi[0]
    br = bi[1:] / bi[:-1] - 1
    lab = regime_labels(ix).reindex(pd.DatetimeIndex(dates), method="ffill").shift(1).to_numpy()[1:]
    half = np.arange(1, len(dates)) < split
    yy = pd.DatetimeIndex(dates).year.to_numpy()[1:]
    z = NormalDist().inv_cdf(1 - 0.05 / 4 / 2)

    def build(port: str, dr: int) -> tuple[np.ndarray, float]:
        w = PORTS[port]
        if w == 1.0:
            return mom_c["full"]
        if w == 0.0:
            return pull_c["full"][dr]
        a, b = ("w50", "w50") if w == 0.5 else ("w70", "w30")
        return mix_curve(mom_c[a][0], pull_c[b][dr][0], w), w * mom_c[a][1] + (1 - w) * pull_c[b][
            dr
        ][1]

    def exc(eq: np.ndarray, mask: np.ndarray) -> float:
        r = eq[1:] / eq[:-1] - 1
        return ann(r[mask]) - ann(br[mask])

    res: dict[str, dict] = {}
    for port in PORTS:
        runs = [build(port, dr) for dr in range(1 if PORTS[port] == 1.0 else draws)]
        st = [curve_stats(e, dates) for e, _ in runs]
        mid = int(np.argsort([s["sharpe"] for s in st])[len(st) // 2])
        res[port] = {
            "eq": runs[mid][0], "expo": float(np.median([x for _, x in runs])),
            "cagr": float(np.median([s["cagr"] for s in st])), "sharpe": float(np.median([s["sharpe"] for s in st])), "mdd": float(np.median([s["mdd"] for s in st])),
            "cagr_lo": float(np.percentile([s["cagr"] for s in st], 5)), "cagr_hi": float(np.percentile([s["cagr"] for s in st], 95)),
            "shA": float(np.median([sharpe(e[: split + 1]) for e, _ in runs])), "shB": float(np.median([sharpe(e[split:]) for e, _ in runs])),
            "exA": float(np.median([exc(e, half) for e, _ in runs])), "exB": float(np.median([exc(e, ~half) for e, _ in runs])),
        }  # fmt: skip
    ist = curve_stats(bench, dates)
    print(
        f"\nBENCHMARK NIFTY500 EQUAL WEIGHT (price): CAGR {100 * ist['cagr']:+.1f}% Sharpe {ist['sharpe']:.2f} maxDD {100 * ist['mdd']:.1f}% | half A Sharpe {sharpe(bench[: split + 1]):.2f}, half B {sharpe(bench[split:]):.2f} | excess in half A / B is vs this index"
    )
    print(
        f"\nPORTFOLIOS (median of {draws} pullback draws; band = 5th-95th percentile of CAGR over draws)"
    )
    for port, r in res.items():
        m, lo, hi, n = monthly_excess(r["eq"], bench, dates, z)
        print(
            f"  {port:18s} CAGR {100 * r['cagr']:+5.1f}% [{100 * r['cagr_lo']:+.0f},{100 * r['cagr_hi']:+.0f}] Sharpe {r['sharpe']:.2f} maxDD {100 * r['mdd']:.0f}% exposure {100 * r['expo']:.0f}% | Sharpe A {r['shA']:.2f} B {r['shB']:.2f} | excess ann. A {100 * r['exA']:+.0f} B {100 * r['exB']:+.0f} pts | monthly excess {100 * m:+.2f}% [{100 * lo:+.2f},{100 * hi:+.2f}] n={n}"
        )

    rm, rp = res["P1 MOM alone"]["eq"], res["P2 PULLBACK alone"]["eq"]
    cm, cp = rm[1:] / rm[:-1] - 1, rp[1:] / rp[:-1] - 1
    print(
        f"\nSLEEVE CORRELATION (daily returns, MOM alone vs median-draw PULLBACK alone): all {np.corrcoef(cm, cp)[0, 1]:+.2f} | "
        + " | ".join(
            f"{g} {np.corrcoef(cm[lab == g], cp[lab == g])[0, 1]:+.2f}"
            for g in ("UP", "MIXED", "DOWN")
        )
    )

    print("\nBY REGIME: annualised return (excess over the equal-weight index), %")
    tab = {}
    for port, r in res.items():
        e = r["eq"]
        rr = e[1:] / e[:-1] - 1
        tab[port] = {
            g: f"{100 * ann(rr[lab == g]):+.0f} ({100 * (ann(rr[lab == g]) - ann(br[lab == g])):+.0f})"
            for g in ("UP", "MIXED", "DOWN")
        }
    tab["INDEX"] = {g: f"{100 * ann(br[lab == g]):+.0f}" for g in ("UP", "MIXED", "DOWN")}
    print(pd.DataFrame(tab).T.to_string())

    print("\nPER-YEAR EXCESS over the equal-weight index, pts (2019 is Nov-Dec only)")
    out = {}
    for port, r in res.items():
        rr = r["eq"][1:] / r["eq"][:-1] - 1
        out[port] = {
            int(y): round(100 * (np.prod(1 + rr[yy == y]) - np.prod(1 + br[yy == y])), 0)
            for y in sorted(set(yy))
        }
    print(pd.DataFrame(out).T.to_string())

    print(
        "\nPRE-REGISTERED RULE: a mix is BETTER than momentum alone only if (a) Sharpe above P1, (b) smaller max drawdown, (c) positive excess in BOTH halves"
    )
    p1 = res["P1 MOM alone"]
    for port in ("P3 50/50", "P4 70/30"):
        r = res[port]
        a, b_, c_ = r["sharpe"] > p1["sharpe"], r["mdd"] > p1["mdd"], r["exA"] > 0 and r["exB"] > 0
        print(
            f"  {port}: (a) Sharpe {r['sharpe']:.2f} vs {p1['sharpe']:.2f} {'yes' if a else 'no'} | (b) maxDD {100 * r['mdd']:.0f} vs {100 * p1['mdd']:.0f} {'yes' if b_ else 'no'} | (c) excess A {100 * r['exA']:+.0f} B {100 * r['exB']:+.0f} {'yes' if c_ else 'no'} => {'BETTER' if a and b_ and c_ else 'NOT BETTER'}"
        )
    print(
        "\nread: one development period; a mix that 'works' here is a candidate for ONE frozen run on 2025-26, not a result. The sleeves share the same universe and engine, so a high correlation means little diversification."
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=20)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.draws)
