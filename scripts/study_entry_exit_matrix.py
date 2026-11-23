# ruff: noqa: E501, E741
"""Entry x exit matrix (2026-11-20): are some of our rules good for BUYING and others good for SELLING, and does a combination beat the parts? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Owner question: "from all our strategies, can we see if some are good for buy and some for sell, can we combine them and get some good results?"
DEV DATA ONLY (before 2025-01-01, asserted). Engine, universe, costs, next-open fills: as study_momentum_deep.py (Rs 10,00,000, 20 slots, idle cash earns 0, DB charges + slippage at slot size).
Every entry requires the stock to be liquid (20d turnover >= Rs 5 cr, outside corporate-action windows) AND above its 100-day average (a common regime gate, so a 100-day exit does not fire on day one).
ENTRIES (7)           E1 MOM 12-1 momentum: top 40 at each month-end | E2 CROSS EMA9/21 + MACD + RSI14 crossed up within 2 sessions (first of run) | E3 PULLBACK EMA50<=close<=EMA20, EMA20>EMA50, 5-10% under the 60-session high, RSI14<50 (first of run)
                      E4 BREAKOUT close above the prior 55-session high close with volume >= 1.5x its 20-day mean (first of run) | E5 LOWVOL the 40 calmest by 60-day volatility at each month-end | E6 DIP the weakest 5% by 5-session return each day (first of run)
                      E7 RANDOM every eligible stock at each month-end, taken in random order (the control: what the universe and the exit alone give)
EXITS (6, sold at the open after the triggering close, at most 250 sessions) X1 close under the 100-day average | X2 EMA9 under EMA21 | X3 close under the highest close since entry minus 3 x ATR14 | X4 12-1 rank outside the top 20% at a month-end
                      X5 TIME sold at the open 20 sessions after entry (the control) | X6 MARKET breadth under 40% of liquid stocks above their 200-day average
Free slots go to candidates in a RANDOM order for E2/E3/E4/E6/E7 (draws, medians reported; earlier studies showed the order moves CAGR by +-9 pts, so it is NOT chosen), in score order for E1/E5.
42 cells. REPORTED, no single PASS/FAIL: CAGR / Sharpe / maxDD / mean exposure matrices; ENTRY effect = mean over exits of (cell - the E7 RANDOM row, same exit); EXIT effect = mean over entries of (cell - the X5 TIME column, same entry), in Sharpe and CAGR;
SPLIT-HALF SELECTION: cells ranked by Sharpe in half A (2019-11..2022-06), the top 3 are then shown in half B (2022-07..2024-12) beside E7 with the same exit and the basket: if the winners of A do not stay good in B, the matrix is noise.
Rank correlation of cell Sharpes A vs B; the 5 best cells over the whole period with a month-clustered excess interval over the basket at 42 looks (alpha 0.05/42).
usage: study_entry_exit_matrix.py [--db URL] [--draws 5] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import month_end_rows, monthly_excess
from study_momentum_deep import mom12_1, rank_pct
from study_trend_cross_deep import (
    CAPITAL,
    END,
    FIRST,
    _first_of_run,
    curve_stats,
    signals,
    simulate,
)

ENTRIES = ["E1 MOM", "E2 CROSS", "E3 PULLBACK", "E4 BREAKOUT", "E5 LOWVOL", "E6 DIP", "E7 RANDOM"]
EXITS = ["X1 DMA100", "X2 EMA", "X3 ATR", "X4 RANK", "X5 TIME", "X6 MARKET"]
N_SLOTS, K, MAXHOLD, HOLD_X5, TOP, SPLIT = 20, 40, 250, 20, 0.2, "2022-07-01"
BIG = 10_000  # "never" for an exit row


def next_true(flag: np.ndarray) -> np.ndarray:
    """For each (row, column): the first row >= row where flag is true, else T + BIG."""
    T = flag.shape[0]
    rows = np.arange(T)[:, None]
    return np.minimum.accumulate(np.where(flag, rows, T + BIG)[::-1], axis=0)[::-1]


def trail_exit(c: np.ndarray, atr: np.ndarray, eo: int, j: int, atr_mult: float = 3.0) -> int:
    """First row >= eo whose close is under (highest close since entry - atr_mult x ATR); a large sentinel if none within MAXHOLD."""
    seg, a = c[eo : eo + MAXHOLD, j], atr[eo : eo + MAXHOLD, j]
    run = np.maximum.accumulate(np.where(np.isfinite(seg), seg, -np.inf))
    hit = np.nonzero(np.isfinite(seg) & np.isfinite(a) & (seg < run - atr_mult * a))[0]
    return eo + int(hit[0]) if len(hit) else eo + MAXHOLD + BIG


def sharpe(eq: np.ndarray) -> float:
    r = eq[1:] / eq[:-1] - 1
    return (
        float(r.mean() / r.std(ddof=1) * np.sqrt(252))
        if len(r) > 2 and r.std() > 0
        else float("nan")
    )


def monthly_pick(
    score: np.ndarray, ok: np.ndarray, rebal: np.ndarray, k: int, largest: bool = True
) -> tuple[np.ndarray, np.ndarray]:
    """(t, j) of the k best by score among ok at each rebalance row (smallest when largest is False)."""
    ts, js = [], []
    for t in rebal:
        cand = np.nonzero(ok[t] & np.isfinite(score[t]))[0]
        s = score[t, cand] if largest else -score[t, cand]
        pick = cand[np.argsort(-s, kind="stable")[:k]]
        ts += [int(t)] * len(pick)
        js += [int(j) for j in pick]
    return np.array(ts, dtype=int), np.array(js, dtype=int)


def selftest() -> None:
    flag = np.zeros((10, 2), bool)
    flag[3, 0] = flag[7, 0] = flag[5, 1] = True
    nt = next_true(flag)
    assert (
        list(nt[:, 0]) == [3, 3, 3, 3, 7, 7, 7, 7, 10 + BIG, 10 + BIG]
        and nt[0, 1] == 5
        and nt[6, 1] == 10 + BIG
    )
    c = np.full((300, 1), 100.0)
    c[10:20, 0] = np.linspace(100, 120, 10)  # rises to a high close of 120
    c[20:, 0] = 118.0  # still within 3 x 1.0 of the high
    c[40, 0] = 116.0  # 120 - 3 = 117: under it
    atr = np.full((300, 1), 1.0)
    assert trail_exit(c, atr, 10, 0) == 40
    assert trail_exit(np.full((300, 1), 100.0), atr, 10, 0) > BIG, (
        "a flat stock never hits the trail"
    )
    ok = np.ones((6, 3), bool)
    score = np.array([[1.0, 3.0, 2.0]] * 6)
    t, j = monthly_pick(score, ok, np.array([2, 4]), 2)
    assert list(j) == [1, 2, 1, 2] and list(t) == [2, 2, 4, 4]
    assert list(monthly_pick(score, ok, np.array([2]), 1, largest=False)[1]) == [0]
    assert sharpe(np.array([1.0, 1.01, 1.0, 1.02, 1.03])) > 0 and np.isnan(
        sharpe(np.array([1.0, 1.0, 1.0, 1.0]))
    )
    print(
        "selftest ok: next_true, ATR trail trigger, month-end picks (largest and smallest), sharpe"
    )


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
    turn20 = (C * V).rolling(20, min_periods=15).mean()
    liquid = (turn20 / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    r0 = int(np.searchsorted(idx, np.datetime64(FIRST)))
    dates = idx[r0:]
    assert idx[-1] < np.datetime64(END), "holdout must not be read"
    split = int(np.searchsorted(dates, np.datetime64(SPLIT)))
    print(
        f"panel {T} sessions x {len(cols)} stocks, dev data to {idx[-1]}; signals from {idx[r0]}, halves split at {SPLIT}; {sc.describe(costs)}"
    )

    # ---- indicators (all causal: row t uses data up to and including t)
    sma100, sma200 = (C.rolling(n, min_periods=int(n * 0.8)).mean() for n in (100, 200))
    ema20, ema50 = (C.ewm(span=n, adjust=False).mean() for n in (20, 50))
    d1 = C.diff()
    rsi = 100 - 100 / (
        1
        + d1.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        / (-d1.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    )
    tr = np.maximum(
        np.maximum((H - L).to_numpy(), (H - C.shift()).abs().to_numpy()),
        (L - C.shift()).abs().to_numpy(),
    )
    atr = pd.DataFrame(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    vol60 = C.pct_change().rolling(60, min_periods=50).std().to_numpy()
    ret5 = (C / C.shift(5) - 1).to_numpy()
    U = liquid & (C > sma100).to_numpy()
    mom = mom12_1(C)
    pct = rank_pct(mom, liquid)
    mrows = month_end_rows(idx, r0)

    # ---- entries: candidate (t, j) pairs; the entry fills at the open of t+1
    sig, nxt_dn = signals(C)
    hi60 = C.rolling(60, min_periods=50).max()
    pull = (
        (C >= ema50)
        & (C <= ema20)
        & (ema20 > ema50)
        & (C <= 0.95 * hi60)
        & (C >= 0.90 * hi60)
        & (rsi < 50)
    ).to_numpy()
    brk = (
        (C > C.shift().rolling(55, min_periods=50).max())
        & (V >= 1.5 * V.rolling(20, min_periods=15).mean())
    ).to_numpy()
    thr = np.nanpercentile(np.where(liquid, ret5, np.nan), 5, axis=1)
    dip = (ret5 <= thr[:, None]) & liquid

    def events(flag: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        f = _first_of_run(pd.DataFrame(flag & U)) & U
        f[:r0] = False
        t_, j_ = np.nonzero(f)
        return t_, j_

    cand: dict[str, tuple[np.ndarray, np.ndarray]] = {
        "E1 MOM": monthly_pick(mom, U, mrows, K),
        "E2 CROSS": events(sig["within 2"]),
        "E3 PULLBACK": events(pull),
        "E4 BREAKOUT": events(brk),
        "E5 LOWVOL": monthly_pick(vol60, U, mrows, K, largest=False),
        "E6 DIP": events(dip),
    }
    mt, mj = np.nonzero(U[mrows])
    cand["E7 RANDOM"] = (mrows[mt], mj)
    print("candidates:", {k: len(v[0]) for k, v in cand.items()})

    # ---- exit rows (the row of the triggering close; sold at the next open)
    nb = next_true((C < sma100).to_numpy())
    nf = next_true((~(pct <= TOP))[mrows])
    breadth = 100 * ((C > sma200).to_numpy() & liquid).sum(1) / np.maximum(liquid.sum(1), 1)
    nm = next_true((breadth < 40)[:, None])[:, 0]

    def exit_rows(name: str, t_: np.ndarray, j_: np.ndarray) -> np.ndarray:
        eo = t_ + 1
        e = np.minimum(eo, T - 1)
        if name == "X5 TIME":
            return np.minimum(eo + HOLD_X5, T)
        if name == "X1 DMA100":
            x = nb[e, j_]
        elif name == "X2 EMA":
            x = nxt_dn[e, j_]
        elif name == "X3 ATR":
            x = np.array([trail_exit(c, atr, int(a), int(b)) for a, b in zip(eo, j_, strict=True)])
        elif name == "X4 RANK":
            m0 = np.searchsorted(mrows, t_, side="right")  # first month-end after the signal day
            hit = nf[np.minimum(m0, len(mrows) - 1), j_]
            x = np.where(
                (m0 < len(mrows)) & (hit < len(mrows)),
                mrows[np.minimum(hit, len(mrows) - 1)],
                T + BIG,
            )
        else:
            x = nm[e]
        return np.minimum(np.minimum(x, eo + MAXHOLD) + 1, T)

    # ---- per-day cost arrays (charges per rupee of a slot-size order) and the slot-size slippage
    sc.ORDER_VALUE = sc.Decimal(CAPITAL / N_SLOTS)
    ov = float(sc.ORDER_VALUE)
    chg_b = np.array([costs.charges(pd.Timestamp(idx[r]).date(), "BUY") for r in range(T)])
    chg_s = np.array([costs.charges(pd.Timestamp(idx[r]).date(), "SELL") for r in range(T)])
    fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731
    slip = lambda t: np.minimum(5 + 500 * ov / np.maximum(t, 1.0), 1000) / 1e4  # noqa: E731

    def cell_trades(en: str, ex: str) -> dict[str, np.ndarray]:
        t_, j_ = cand[en]
        keep = (t_ + 1 < T) & np.isfinite(o[np.minimum(t_ + 1, T - 1), j_])
        t_, j_ = t_[keep], j_[keep]
        eo = t_ + 1
        xo = exit_rows(ex, t_, j_)
        for _ in range(5):  # suspended on the exit day: next session with an open
            gap = (xo < T) & ~np.isfinite(o[np.minimum(xo, T - 1), j_])
            xo = np.where(gap, xo + 1, xo)
        k = (xo >= T) | np.isfinite(o[np.minimum(xo, T - 1), j_])
        t_, j_, eo, xo = t_[k], j_[k], eo[k], np.minimum(xo[k], T)
        xo_ = np.minimum(xo, T - 1)
        return {
            "t": t_, "j": j_, "eo": eo, "xo": xo, "rank": np.zeros(len(t_)),
            "ec": chg_b[eo] + slip(fl(o[eo, j_] * v[eo, j_])), "xc": chg_s[xo_] + slip(fl(o[xo_, j_] * v[xo_, j_])),
        }  # fmt: skip

    # ---- benchmark: monthly-rebalanced equal-weight basket of the liquid stocks
    bm = np.full(T, np.nan)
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

    # ---- the matrix
    metric: dict[str, dict[tuple[str, str], float]] = {
        k: {} for k in ("cagr", "sharpe", "mdd", "expo", "sh_a", "sh_b")
    }
    curves: dict[tuple[str, str], np.ndarray] = {}
    for en in ENTRIES:
        scored = en in ("E1 MOM", "E5 LOWVOL")
        for ex in EXITS:
            base_tr = cell_trades(en, ex)
            runs = []
            for k in range(1 if scored else draws):
                tt = dict(base_tr)
                if en == "E1 MOM":
                    tt["rank"] = mom[tt["t"], tt["j"]]
                elif en == "E5 LOWVOL":
                    tt["rank"] = -vol60[tt["t"], tt["j"]]
                else:
                    tt["rank"] = np.random.default_rng(k + 1).random(len(tt["t"]))
                res = simulate(o, cff, tt, N_SLOTS, r0, CAPITAL)
                eq = res["eq"][r0:] / CAPITAL
                assert np.isfinite(eq).all(), f"NaN equity in {en}/{ex}"
                runs.append((eq, float(np.nanmean(res["exposure"][r0:]))))
            st = [curve_stats(e, dates) for e, _ in runs]
            for key, vals in (
                ("cagr", [s["cagr"] for s in st]), ("sharpe", [s["sharpe"] for s in st]), ("mdd", [s["mdd"] for s in st]), ("expo", [x for _, x in runs]),
                ("sh_a", [sharpe(e[: split + 1]) for e, _ in runs]), ("sh_b", [sharpe(e[split:]) for e, _ in runs]),
            ):  # fmt: skip
                metric[key][(en, ex)] = float(np.median(vals))
            curves[(en, ex)] = runs[int(np.argsort([s["sharpe"] for s in st])[len(st) // 2])][0]
        print(f"  done {en}", flush=True)

    def table(key: str, scale: float, fmt: str) -> pd.DataFrame:
        return pd.DataFrame(
            {ex: {en: fmt.format(scale * metric[key][(en, ex)]) for en in ENTRIES} for ex in EXITS}
        )

    bst = curve_stats(bm, dates)
    print(
        f"\nBASKET {100 * bst['cagr']:+.1f}% Sharpe {bst['sharpe']:.2f} maxDD {100 * bst['mdd']:.1f}% (Sharpe half A {sharpe(bm[: split + 1]):.2f}, half B {sharpe(bm[split:]):.2f})"
    )
    for title, key, scale, fmt in (
        ("CAGR %", "cagr", 100, "{:+.1f}"),
        ("Sharpe", "sharpe", 1, "{:.2f}"),
        ("max drawdown %", "mdd", 100, "{:.0f}"),
        ("mean exposure %", "expo", 100, "{:.0f}"),
    ):
        print(f"\n{title} (median over draws)")
        print(table(key, scale, fmt).to_string())

    def effect(key: str, by: str) -> pd.Series:
        if by == "entry":
            return pd.Series(
                {
                    en: np.mean(
                        [metric[key][(en, ex)] - metric[key][("E7 RANDOM", ex)] for ex in EXITS]
                    )
                    for en in ENTRIES
                    if en != "E7 RANDOM"
                }
            )
        return pd.Series(
            {
                ex: np.mean(
                    [metric[key][(en, ex)] - metric[key][(en, "X5 TIME")] for en in ENTRIES]
                )
                for ex in EXITS
                if ex != "X5 TIME"
            }
        )

    print("\nENTRY effect vs the RANDOM entry with the same exit (mean over the 6 exits)")
    print(
        pd.DataFrame(
            {"Sharpe": effect("sharpe", "entry"), "CAGR pts": 100 * effect("cagr", "entry")}
        )
        .round(2)
        .to_string()
    )
    print(
        "\nEXIT effect vs the 20-session TIME exit with the same entry (mean over the 7 entries); exposure differs by exit, see the exposure table"
    )
    print(
        pd.DataFrame({"Sharpe": effect("sharpe", "exit"), "CAGR pts": 100 * effect("cagr", "exit")})
        .round(2)
        .to_string()
    )

    a = pd.Series(metric["sh_a"])
    b = pd.Series(metric["sh_b"])
    print(
        f"\nSPLIT-HALF: rank correlation of the 42 cells' Sharpe, half A vs half B = {a.rank().corr(b.rank()):.2f} (near 0 = noise, near 1 = stable)"
    )
    print(f"  median cell Sharpe: A {a.median():.2f}  B {b.median():.2f}")
    for k in a.sort_values(ascending=False).index[:3]:
        print(
            f"  top-3 by A: {k[0]:12s} + {k[1]:10s} Sharpe A {a[k]:.2f} -> B {b[k]:.2f} | same exit with RANDOM entry B {metric['sh_b'][('E7 RANDOM', k[1])]:.2f} | basket B {sharpe(bm[split:]):.2f}"
        )
    z = NormalDist().inv_cdf(1 - 0.05 / 42 / 2)
    print(
        "\nBEST 5 CELLS over the whole period (by Sharpe), monthly excess vs the basket, 42-look 99.9% interval:"
    )
    for k in pd.Series(metric["sharpe"]).sort_values(ascending=False).index[:5]:
        m, lo, hi, n = monthly_excess(curves[k], bm, dates, z)
        print(
            f"  {k[0]:12s} + {k[1]:10s} CAGR {100 * metric['cagr'][k]:+5.1f}% Sharpe {metric['sharpe'][k]:.2f} maxDD {100 * metric['mdd'][k]:.0f}% exposure {100 * metric['expo'][k]:.0f}% | A {a[k]:.2f} B {b[k]:.2f} | excess {100 * m:+.2f}% [{100 * lo:+.2f},{100 * hi:+.2f}]"
        )
    print(
        "\nread: one development period, 42 cells = 42 looks. Entry/exit effects are averages over the other dimension; the split-half table says whether picking the best cell in the first half works in the second."
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=5)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.draws)
