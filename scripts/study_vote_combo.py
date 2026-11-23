# ruff: noqa: E501, E741
"""Vote combination study (2026-11-21): if several of our rules agree, is the call better? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Owner question: "run multiple studies; if they give buy then buy, if more than 1 give sell then sell, with all possible combinations".
DEV DATA ONLY (before 2025-01-01, asserted). Engine, universe, costs, next-open fills, 20 slots, Rs 10,00,000, idle cash earns 0: as study_entry_exit_matrix.py.
Every entry needs the stock liquid (20d turnover >= Rs 5 cr, outside corporate-action windows) AND above its 100-day average.
BUY VOTERS (5, each a per-day yes/no state) B1 MOM in the top 20% by 12-1 momentum | B2 CROSS EMA9/21 + MACD + RSI14 crossed up within 2 sessions | B3 PULLBACK (EMA50<=close<=EMA20, EMA20>EMA50, 5-10% under the 60d high, RSI<50) fired in the last 5 sessions
                  B4 BREAKOUT (close over the prior 55-session high close, volume >= 1.5x 20d mean) fired in the last 5 sessions | B5 LOWVOL the calmest 20% by 60-day volatility
BUY RULES (28)    the 5 single voters | every PAIR and every TRIPLE where ALL members agree (10 + 10) | ">=2 of 5" | ">=3 of 5" | RANDOM (every eligible stock at each month-end, the control). Entry at the open after the first day the rule turns on.
SELL VOTERS (5)   S1 close under the 100-day average | S2 EMA9 under EMA21 | S3 close under the highest close of the last 22 sessions minus 3 x ATR14 | S4 12-1 rank outside the top 20% | S5 market breadth under 40% of liquid stocks above their 200-day average
SELL RULES (8)    the 5 single voters | ">=2 of 5" | ">=3 of 5" | TIME (sold 20 sessions after entry, the control). Sold at the open after the first triggering close, at most 250 sessions.
224 cells, event entries taken in random order (3 draws, medians; earlier studies showed the order moves CAGR by +-9 pts so it is NOT chosen). REPORTED, no single PASS/FAIL:
  CAGR / Sharpe / maxDD matrices; VOTE effect = cell with the agreed rule minus the mean of its member rules (same sell rule): does agreement beat its parts?; ">=2 of 5" sell vs the single sells;
  SPLIT-HALF (2019-11..2022-06 vs 2022-07..2024-12): rank correlation of the cells' Sharpe, and the top 5 of half A in half B beside RANDOM with the same sell; best 5 cells with a month-clustered excess interval over the basket at 224 looks.
usage: study_vote_combo.py [--db URL] [--draws 3] | --selftest"""

import argparse
import itertools
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import month_end_rows, monthly_excess
from study_entry_exit_matrix import MAXHOLD, N_SLOTS, SPLIT, TOP, next_true, sharpe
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

BUY = ["B1 MOM", "B2 CROSS", "B3 PULLBACK", "B4 BREAKOUT", "B5 LOWVOL"]
SELL = ["S1 DMA100", "S2 EMA", "S3 ATR", "S4 RANK", "S5 MARKET"]
HOLD_TIME = 20


def vote_rules(b: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Buy rule name -> boolean (row, stock) flag from the per-voter states."""
    out = dict(b)
    for n in (2, 3):
        for combo in itertools.combinations(BUY, n):
            out[" & ".join(k[:2] for k in combo)] = np.logical_and.reduce([b[k] for k in combo])
    out[">=2 of 5"] = np.sum([b[k] for k in BUY], axis=0) >= 2
    out[">=3 of 5"] = np.sum([b[k] for k in BUY], axis=0) >= 3
    return out


def members(rule: str) -> list[str]:
    """The single voters an agreed rule is made of (empty for singles and counts)."""
    return [k for k in BUY if k[:2] in rule.split(" & ")] if " & " in rule else []


def recent(flag: np.ndarray, n: int) -> np.ndarray:
    return pd.DataFrame(flag).rolling(n, min_periods=1).max().to_numpy().astype(bool)


def regime_labels(close: pd.Series) -> pd.Series:
    """UP: above a rising 200-day average; DOWN: below a falling one; MIXED otherwise. NaN until the average exists."""
    sma = close.rolling(200, min_periods=150).mean()
    prev = sma.shift(20)
    lab = pd.Series("MIXED", index=close.index, dtype=object)
    lab[(close > sma) & (sma > prev)] = "UP"
    lab[(close < sma) & (sma < prev)] = "DOWN"
    lab[prev.isna()] = np.nan
    return lab


def ann(r: np.ndarray) -> float:
    """Annualised compounded return from daily returns."""
    return float(np.exp(np.log1p(r).mean() * 252) - 1) if len(r) else float("nan")


def selftest() -> None:
    up = pd.Series(np.linspace(100, 300, 400))
    assert (
        regime_labels(up).iloc[-1] == "UP"
        and regime_labels(up[::-1].reset_index(drop=True)).iloc[-1] == "DOWN"
        and np.isnan(regime_labels(up).iloc[0])
    )
    assert abs(ann(np.full(252, 0.001)) - (1.001**252 - 1)) < 1e-9 and np.isnan(ann(np.array([])))
    f = np.zeros((8, 1), bool)
    f[2, 0] = True
    r = recent(f, 3)
    assert list(r[:, 0]) == [False, False, True, True, True, False, False, False]
    st = {k: np.zeros((4, 2), bool) for k in BUY}
    st["B1 MOM"][1, 0] = st["B2 CROSS"][1, 0] = st["B1 MOM"][2, 1] = st["B3 PULLBACK"][3, 1] = st[
        "B4 BREAKOUT"
    ][3, 1] = st["B1 MOM"][3, 1] = True
    rules = vote_rules(st)
    assert len(rules) == 5 + 10 + 10 + 2
    assert rules["B1 & B2"][1, 0] and not rules["B1 & B2"][2, 1], "AND needs both members"
    assert (
        rules[">=2 of 5"][1, 0]
        and not rules[">=2 of 5"][2, 1]
        and rules[">=3 of 5"][3, 1]
        and not rules[">=3 of 5"][1, 0]
    )
    assert (
        members("B1 & B3") == ["B1 MOM", "B3 PULLBACK"]
        and members("B1 MOM") == []
        and members(">=2 of 5") == []
    )
    print("selftest ok: recent window, 27 agreed buy rules, AND vs count votes, members")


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

    # ---- indicators (causal: row t uses data up to and including t)
    sma100, sma200 = (C.rolling(n, min_periods=int(n * 0.8)).mean() for n in (100, 200))
    ema9, ema20, ema21, ema50 = (C.ewm(span=n, adjust=False).mean() for n in (9, 20, 21, 50))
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
    atr = pd.DataFrame(tr, index=C.index, columns=C.columns).ewm(alpha=1 / 14, adjust=False).mean()
    vol60 = C.pct_change().rolling(60, min_periods=50).std().to_numpy()
    U = liquid & (C > sma100).to_numpy()
    mom = mom12_1(C)
    pct = rank_pct(mom, liquid)
    mrows = month_end_rows(idx, r0)
    sig, _ = signals(C)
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
    calm = np.where(liquid, vol60, np.nan)
    lowvol = vol60 <= np.nanpercentile(calm, 20, axis=1)[:, None]

    buy_states = {
        "B1 MOM": np.isfinite(pct) & (pct <= TOP),
        "B2 CROSS": recent(
            np.asarray(sig["within 2"], bool), 2
        ),  # the repo's flag is the first day of a run; hold it 2 sessions as a state
        "B3 PULLBACK": recent(pull, 5),
        "B4 BREAKOUT": recent(brk, 5),
        "B5 LOWVOL": lowvol & liquid,
    }
    breadth = 100 * ((C > sma200).to_numpy() & liquid).sum(1) / np.maximum(liquid.sum(1), 1)
    sell_states = {
        "S1 DMA100": (C < sma100).to_numpy(),
        "S2 EMA": (ema9 < ema21).to_numpy(),
        "S3 ATR": (C < C.rolling(22, min_periods=5).max() - 3 * atr).to_numpy(),
        "S4 RANK": np.isfinite(pct) & (pct > TOP),
        "S5 MARKET": np.repeat((breadth < 40)[:, None], len(cols), axis=1),
    }
    votes = np.sum(list(sell_states.values()), axis=0)
    sell_flags = {**sell_states, ">=2 of 5": votes >= 2, ">=3 of 5": votes >= 3}
    next_sell = {k: next_true(f) for k, f in sell_flags.items()}

    cand: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for name, flag in vote_rules(buy_states).items():
        f = _first_of_run(pd.DataFrame(flag & U)) & U
        f[:r0] = False
        cand[name] = np.nonzero(f)
    mt, mj = np.nonzero(U[mrows])
    cand["RANDOM"] = (mrows[mt], mj)
    mt, mj = np.nonzero(liquid[mrows])  # truly random: liquid only, no above-100-day-average gate
    cand["RANDOM-ALL"] = (mrows[mt], mj)
    print("candidates:", {k: len(v[0]) for k, v in cand.items()}, flush=True)
    EX = [*sell_flags, "TIME"]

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
        if ex == "TIME":
            xo = np.minimum(eo + HOLD_TIME, T)
        else:
            xo = np.minimum(
                np.minimum(next_sell[ex][np.minimum(eo, T - 1), j_], eo + MAXHOLD) + 1, T
            )
        for _ in range(5):  # suspended on the exit day: next session with an open
            gap = (xo < T) & ~np.isfinite(o[np.minimum(xo, T - 1), j_])
            xo = np.where(gap, xo + 1, xo)
        k = (xo >= T) | np.isfinite(o[np.minimum(xo, T - 1), j_])
        t_, j_, eo, xo = t_[k], j_[k], eo[k], np.minimum(xo[k], T)
        xo_ = np.minimum(xo, T - 1)
        return {"t": t_, "j": j_, "eo": eo, "xo": xo, "rank": np.zeros(len(t_)), "ec": chg_b[eo] + slip(fl(o[eo, j_] * v[eo, j_])), "xc": chg_s[xo_] + slip(fl(o[xo_, j_] * v[xo_, j_]))}  # fmt: skip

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

    keys = ("cagr", "sharpe", "mdd", "expo", "sh_a", "sh_b", "n")
    metric: dict[str, dict[tuple[str, str], float]] = {k: {} for k in keys}
    curves: dict[tuple[str, str], np.ndarray] = {}
    for en in cand:
        for ex in EX:
            base_tr = cell_trades(en, ex)
            runs = []
            for k in range(draws):
                tt = dict(base_tr)
                tt["rank"] = np.random.default_rng(k + 1).random(len(tt["t"]))
                res = simulate(o, cff, tt, N_SLOTS, r0, CAPITAL)
                eq = res["eq"][r0:] / CAPITAL
                assert np.isfinite(eq).all(), f"NaN equity in {en}/{ex}"
                runs.append((eq, float(np.nanmean(res["exposure"][r0:])), len(res["done"])))
            st = [curve_stats(e, dates) for e, _, _ in runs]
            for key, vals in (
                ("cagr", [s["cagr"] for s in st]), ("sharpe", [s["sharpe"] for s in st]), ("mdd", [s["mdd"] for s in st]), ("expo", [x for _, x, _ in runs]),
                ("sh_a", [sharpe(e[: split + 1]) for e, _, _ in runs]), ("sh_b", [sharpe(e[split:]) for e, _, _ in runs]), ("n", [n for _, _, n in runs]),
            ):  # fmt: skip
                metric[key][(en, ex)] = float(np.nanmedian(vals))
            curves[(en, ex)] = runs[int(np.argsort([s["sharpe"] for s in st])[len(st) // 2])][0]
        print(f"  done {en}", flush=True)

    rows_ = list(cand)
    yr = pd.DatetimeIndex(dates).year

    def by_year(eq: np.ndarray) -> list[float]:
        s = pd.Series(eq, index=yr).groupby(level=0).last()
        return list(100 * s.pct_change().fillna(s.iloc[0] / eq[0] - 1))

    print(
        "\nPER-YEAR RETURN % (calendar year; 2019 is Nov-Dec only), the basket and the median-draw curve of each cell"
    )
    yt = {"BASKET": by_year(bm)}
    for en in [*BUY, "B1 & B4", "B1 & B5", ">=2 of 5", "RANDOM", "RANDOM-ALL"]:
        for ex in ("S1 DMA100", "TIME"):
            yt[f"{en} + {ex[:2]}"] = by_year(curves[(en, ex)])
    print(pd.DataFrame(yt, index=sorted(set(yr))).T.round(0).to_string())
    bst = curve_stats(bm, dates)
    print(
        f"\nBASKET {100 * bst['cagr']:+.1f}% Sharpe {bst['sharpe']:.2f} maxDD {100 * bst['mdd']:.1f}% (Sharpe half A {sharpe(bm[: split + 1]):.2f}, half B {sharpe(bm[split:]):.2f})"
    )
    for title, key, scale, fmt in (
        ("CAGR %", "cagr", 100, "{:+.0f}"),
        ("Sharpe", "sharpe", 1, "{:.2f}"),
        ("max drawdown %", "mdd", 100, "{:.0f}"),
        ("trades per run", "n", 1, "{:.0f}"),
    ):
        print(f"\n{title} (median over draws)")
        print(
            pd.DataFrame(
                {ex: {en: fmt.format(scale * metric[key][(en, ex)]) for en in rows_} for ex in EX}
            ).to_string()
        )

    print(
        "\nVOTE EFFECT: agreed rule minus the mean of its members, same sell rule (mean over the 8 sells); + means agreement helps"
    )
    eff = []
    for en in rows_:
        m = members(en)
        if m:
            ds = np.mean(
                [
                    metric["sharpe"][(en, ex)] - np.mean([metric["sharpe"][(k, ex)] for k in m])
                    for ex in EX
                ]
            )
            dc = 100 * np.mean(
                [
                    metric["cagr"][(en, ex)] - np.mean([metric["cagr"][(k, ex)] for k in m])
                    for ex in EX
                ]
            )
            eff.append((en, ds, dc, np.mean([metric["n"][(en, ex)] for ex in EX])))
    e = (
        pd.DataFrame(eff, columns=["rule", "dSharpe", "dCAGR pts", "trades"])
        .set_index("rule")
        .round(2)
    )
    print(e.sort_values("dSharpe", ascending=False).to_string())
    print(
        f"  pairs: mean dSharpe {e.iloc[:10].dSharpe.mean():+.2f}, triples {e.iloc[10:].dSharpe.mean():+.2f}; share of agreed rules that beat their parts: {(e.dSharpe > 0).mean():.0%}"
    )

    print("\nSELL VOTE: '>=2 of 5' vs the single sells, per buy rule")
    sv = pd.DataFrame(
        {
            en: {
                "dSharpe vs mean": metric["sharpe"][(en, ">=2 of 5")]
                - np.mean([metric["sharpe"][(en, s)] for s in SELL]),
                "dSharpe vs best": metric["sharpe"][(en, ">=2 of 5")]
                - max(metric["sharpe"][(en, s)] for s in SELL),
                "dCAGR vs mean": 100
                * (
                    metric["cagr"][(en, ">=2 of 5")]
                    - np.mean([metric["cagr"][(en, s)] for s in SELL])
                ),
            }
            for en in rows_
        }
    ).T.round(2)
    print(sv.to_string())
    print(
        f"  buy rules where the 2-of-5 sell beats the mean single sell: {(sv['dSharpe vs mean'] > 0).mean():.0%}; beats the best single sell: {(sv['dSharpe vs best'] > 0).mean():.0%}"
    )

    a, b = pd.Series(metric["sh_a"]), pd.Series(metric["sh_b"])
    print(
        f"\nSPLIT-HALF: rank correlation of the {len(a)} cells' Sharpe, half A vs B = {a.rank().corr(b.rank()):.2f} (near 0 = noise); median cell Sharpe A {a.median():.2f} B {b.median():.2f}"
    )
    for k in a.sort_values(ascending=False).index[:5]:
        print(
            f"  top-5 by A: {k[0]:14s} + {k[1]:10s} Sharpe A {a[k]:.2f} -> B {b[k]:.2f} | RANDOM entry same sell B {b[('RANDOM', k[1])]:.2f} | basket B {sharpe(bm[split:]):.2f}"
        )
    z = NormalDist().inv_cdf(1 - 0.05 / len(a) / 2)
    print(
        f"\nBEST 5 CELLS over the whole period (by Sharpe), monthly excess vs the basket, {len(a)}-look interval:"
    )
    for k in pd.Series(metric["sharpe"]).sort_values(ascending=False).index[:5]:
        m, lo, hi, n = monthly_excess(curves[k], bm, dates, z)
        print(
            f"  {k[0]:14s} + {k[1]:10s} CAGR {100 * metric['cagr'][k]:+5.1f}% Sharpe {metric['sharpe'][k]:.2f} maxDD {100 * metric['mdd'][k]:.0f}% trades {metric['n'][k]:.0f} | A {a[k]:.2f} B {b[k]:.2f} | excess {100 * m:+.2f}% [{100 * lo:+.2f},{100 * hi:+.2f}]"
        )
    # ---- by regime, against the NIFTY500 EQUAL WEIGHT index (regime at the prior close, so no look-ahead)
    ix = pd.Series({pd.Timestamp(a): b for a, b in nix})
    lab = regime_labels(ix).reindex(pd.DatetimeIndex(dates), method="ffill").shift(1).to_numpy()[1:]
    bi = ix.reindex(pd.DatetimeIndex(dates), method="ffill").to_numpy()
    br, bk = bi[1:] / bi[:-1] - 1, bm[1:] / bm[:-1] - 1
    half = np.arange(1, len(dates)) < split
    REG = ["UP", "MIXED", "DOWN"]
    print(
        "\nREGIMES (NIFTY500 EQUAL WEIGHT vs its 200-day average, at the prior close): days, share, index and our basket annualised return inside the regime"
    )
    for g in REG:
        m = lab == g
        print(
            f"  {g:6s} days {m.sum():4d} ({100 * m.mean():.0f}%) | index {100 * ann(br[m]):+6.1f}% | our basket {100 * ann(bk[m]):+6.1f}% | days in half A {int((m & half).sum())}, half B {int((m & ~half).sum())}"
        )

    def reg_ex(k: tuple[str, str], g: str, mask: np.ndarray | None = None) -> tuple[float, float]:
        e = curves[k]
        r = e[1:] / e[:-1] - 1
        m = (lab == g) if mask is None else (lab == g) & mask
        return ann(r[m]), ann(r[m]) - ann(br[m])

    sel = [
        ("B1 MOM", "S1 DMA100"),
        ("B1 MOM", "S2 EMA"),
        ("B2 CROSS", "S2 EMA"),
        ("B3 PULLBACK", "S1 DMA100"),
        ("B4 BREAKOUT", "S1 DMA100"),
        ("B5 LOWVOL", "S1 DMA100"),
        ("B1 & B5", "S1 DMA100"),
        ("B1 & B4", ">=2 of 5"),
        (">=2 of 5", ">=2 of 5"),
        ("RANDOM", "S1 DMA100"),
        ("RANDOM-ALL", "TIME"),
    ]
    print(
        "\nSELECTED RULES by regime: annualised return (excess over the equal-weight index in that regime), %"
    )
    tab = {
        f"{a} + {b[:8]}": {
            g: f"{100 * reg_ex((a, b), g)[0]:+.0f} ({100 * reg_ex((a, b), g)[1]:+.0f})" for g in REG
        }
        for a, b in sel
        if (a, b) in curves
    }
    print(pd.DataFrame(tab).T.to_string())

    allk = list(curves)
    ex = pd.DataFrame({g: {k: reg_ex(k, g)[1] for k in allk} for g in REG})
    print(
        f"\nALL {len(allk)} CELLS by regime: median excess over the index (pts) and share of cells beating it"
    )
    print(
        pd.DataFrame(
            {"median excess pts": 100 * ex.median(), "share beating %": 100 * (ex > 0).mean()}
        )
        .round(0)
        .to_string()
    )

    print(
        "\nDOES KNOWING THE REGIME HELP? best 3 cells per regime in half A (by excess), then the same cells in half B, beside the median cell in half B"
    )
    for g in REG:
        a_ex = pd.Series({k: reg_ex(k, g, half)[1] for k in allk}).dropna()
        b_ex = pd.Series({k: reg_ex(k, g, ~half)[1] for k in allk}).dropna()
        top = a_ex.sort_values(ascending=False).index[:3]
        print(
            f"  {g:6s} median cell in B {100 * b_ex.median():+6.1f} pts | rank correlation of cell excess A vs B {a_ex.rank().corr(b_ex.rank()):+.2f} | "
            + "; ".join(
                f"{k[0]}+{k[1][:6]} A {100 * a_ex[k]:+.0f} -> B {100 * b_ex.get(k, np.nan):+.0f}"
                for k in top
            )
        )

    print(
        "\nPER-YEAR EXCESS over the equal-weight index, pts (calendar year; 2019 is Nov-Dec only)"
    )
    yy = pd.DatetimeIndex(dates).year.to_numpy()[1:]
    out = {}
    for a, b in sel:
        if (a, b) in curves:
            r = curves[(a, b)][1:] / curves[(a, b)][:-1] - 1
            out[f"{a} + {b[:8]}"] = {
                int(y): round(100 * (np.prod(1 + r[yy == y]) - np.prod(1 + br[yy == y])), 0)
                for y in sorted(set(yy))
            }
    print(pd.DataFrame(out).T.to_string())
    print(
        "\nread: one development period, many cells = many looks. Agreement only counts if the VOTE EFFECT is positive on average AND the top cells of half A hold in half B."
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=3)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.draws)
