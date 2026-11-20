# ruff: noqa: E501, E741
"""Trend-cross deep study (2026-11-20): regime, winner concentration, entry timing and a real portfolio, for the owner's "EMA9/21 + MACD + RSI14 all CROSSED up" rule. RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Owner review A-D (verified: sound; "the third strategy" = study_trend_rule.py's 'each CROSSED up within the last 5 days' = 16,093 entries incl. 2025-26; this study uses DEV DATA ONLY, bars before 2025-01-01, the protected holdout is not read).
Differences from study_trend_rule.py, on purpose: REAL prices (entry = OPEN of the session after the signal close; the exit signal is also known only at a close, so exit = OPEN of the next session), DB-schedule costs + slippage,
a FAIR market (mean buy-and-hold return of the stocks liquid on the signal day over the trade's own open->open window), and month-clustered intervals (holds overlap).
Signals (all causal): EMA9/EMA21 (adjust=False), MACD(12,26,9) above its signal, RSI14 (Wilder) above 50; ce/cm/cr = the day each one crosses up. Entry = the first day of a run (none in the 10 days before) on which all three are up AND
  within N sessions (a window of N bars including today): "same day" N=1 | "within 2" N=2 | "within 5" N=5 (= the owner's rule, the PRIMARY) | "within 10" N=10 | ordered, last cross of each within 10 bars, strict order and the third crossing today:
  "EMA>MACD>RSI" and "MACD>EMA>RSI" | CONTROL "state only": all three simply up (no cross needed, first of run).
Exit signal = first close with EMA9 under EMA21 (or 60 sessions after entry); sold at the next open. Trades still open at 2024-12-31 are dropped from trade statistics and kept (marked to market) in the portfolio.
Universe: liquid (20-day mean turnover >= Rs 5 crore), outside +-25/+22 sessions of a price-changing corporate action; signal days 2019-11-01 .. 2024-12-31. Trade costs: order Rs 20,000 (portfolio: capital / N).
A  REGIME (primary variant, entry day): NIFTY 500 above/below its 200-day average; stock above/below its own 200-day average; NIFTY 500 20-session return >0 / <=0; market volatility high/low (20-day stdev of NIFTY 500 daily returns above/below its own trailing 252-day median); 2x2 of the two 200-day tests.
B  WINNERS (every variant): mean net return, median, mean without the top 1% and top 5% of trades, share of net profit from the top 10% of trades. 'Concentrated' = mean without the top 5% <= 0.
C  ENTRY TIMING: net excess vs the fair market per variant, 99.3% month-clustered CI (7 variants), years positive 2020-24 of 5. Edge = CI above 0 AND >=4/5 years AND >=300 trades; else FAIL (<300 = INCONCLUSIVE).
D  PORTFOLIO: Rs 10,00,000, N = 5 / 10 / 15 equal slots (slot = equity of the previous close / N), no second position in a stock already held, signals taken in order of highest 20-day turnover (a liquidity rule, NOT a return rule),
   entry/exit at opens with the DB charges + slippage of the slot size, daily mark-to-market at closes, idle cash earns 0. Reports CAGR, Sharpe (daily, rf 0, x sqrt 252), max drawdown, exposure, one-way turnover per year, trades, win rate, by-year returns.
   Benchmarks over the same days: NIFTY 500 price index and a monthly-rebalanced equal-weight basket of the liquid stocks. PORTFOLIO VERDICT per N: STRONG = CAGR and Sharpe above the equal-weight basket's; WEAK = above NIFTY 500's CAGR and Sharpe only; else FAIL.
   Primary = within-5 variant at each N; all variants shown at N=10.
usage: study_trend_cross_deep.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

FIRST, END, MAXHOLD, CAPITAL = "2019-11-01", "2025-01-01", 60, 1_000_000.0
VARIANTS = [
    "same day",
    "within 2",
    "within 5",
    "within 10",
    "EMA>MACD>RSI",
    "MACD>EMA>RSI",
    "state only",
]
PRIMARY = "within 5"


# ----------------------------------------------------------------------------------------------- signals
def _first_of_run(ok: pd.DataFrame) -> np.ndarray:
    return (
        ok & ~ok.shift(1, fill_value=False).rolling(10, min_periods=1).max().astype(bool)
    ).to_numpy()


def signals(C: pd.DataFrame) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Entry-day flags per variant, and for each (row, stock) the first row >= row where EMA9 closes under EMA21."""
    T = len(C)
    ema9, ema21 = (C.ewm(span=n, adjust=False).mean() for n in (9, 21))
    macd = C.ewm(span=12, adjust=False).mean() - C.ewm(span=26, adjust=False).mean()
    macd_up = macd > macd.ewm(span=9, adjust=False).mean()
    d = C.diff()
    rsi = 100 - 100 / (
        1
        + d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        / (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    )
    state = (ema9 > ema21) & macd_up & (rsi > 50)
    ce = (ema9 > ema21) & (ema9.shift(1) <= ema21.shift(1))
    cm = macd_up & ~macd_up.shift(1, fill_value=False).astype(bool)
    cr = (rsi > 50) & (rsi.shift(1) <= 50)
    recent = lambda f, n: f.astype(float).rolling(n, min_periods=1).max() == 1  # noqa: E731
    out = {"state only": _first_of_run(state)}
    for name, n in (("same day", 1), ("within 2", 2), ("within 5", 5), ("within 10", 10)):
        out[name] = _first_of_run(recent(ce, n) & recent(cm, n) & recent(cr, n) & state)
    rows = np.arange(T)[:, None]
    lc = {
        k: pd.DataFrame(np.where(f.to_numpy(), rows, np.nan)).ffill().to_numpy()
        for k, f in (("e", ce), ("m", cm), ("r", cr))
    }
    with np.errstate(invalid="ignore"):
        near = np.all([(rows - lc[k]) <= 9 for k in "emr"], axis=0) & (lc["r"] == rows)
        out["EMA>MACD>RSI"] = _first_of_run(
            pd.DataFrame(near & (lc["e"] < lc["m"]) & (lc["m"] < lc["r"]) & state.to_numpy())
        )
        out["MACD>EMA>RSI"] = _first_of_run(
            pd.DataFrame(near & (lc["m"] < lc["e"]) & (lc["e"] < lc["r"]) & state.to_numpy())
        )
    cross_dn = ((ema9 < ema21) & (ema9.shift(1) >= ema21.shift(1))).to_numpy()
    big = T + 10_000
    nxt_dn = np.minimum.accumulate(np.where(cross_dn, rows, big)[::-1], axis=0)[::-1]
    return out, nxt_dn


def build_trades(entry: np.ndarray, nxt_dn: np.ndarray, o: np.ndarray) -> dict[str, np.ndarray]:
    """Trades from entry-day flags: entry open t+1, exit open the session after the exit signal. xo == T means still open at the end of the data."""
    T = o.shape[0]
    t, j = np.nonzero(entry)
    k = t + 1 < T
    t, j = t[k], j[k]
    eo = t + 1
    k = np.isfinite(o[eo, j])
    t, j, eo = t[k], j[k], eo[k]
    xo = np.minimum(nxt_dn[eo, j], t + MAXHOLD) + 1
    for _ in range(5):  # a suspended stock has no open: take the next session that has one
        bad = (xo < T) & ~np.isfinite(o[np.minimum(xo, T - 1), j])
        xo = np.where(bad, xo + 1, xo)
    k = (xo >= T) | np.isfinite(o[np.minimum(xo, T - 1), j])
    return {"t": t[k], "j": j[k], "eo": eo[k], "xo": np.minimum(xo[k], T)}


def simulate(
    o: np.ndarray, cff: np.ndarray, tr: dict[str, np.ndarray], n_slots: int, r0: int, capital: float
) -> dict:
    """Portfolio engine on arrays (testable without a database). tr needs t, j, eo, xo, rank (higher = taken first), ec, xc (entry/exit cost fractions)."""
    T = o.shape[0]
    by_day: dict[int, list[int]] = {}
    for i in np.argsort(tr["eo"], kind="stable"):
        by_day.setdefault(int(tr["eo"][i]), []).append(int(i))
    cash, held, eq, expo = capital, {}, np.full(T, np.nan), np.full(T, np.nan)
    bought = sold = 0.0
    done = []  # (net return of the trade incl. costs, hold sessions)
    for r in range(r0, T):
        for j in [j for j, p in held.items() if p["xo"] == r]:  # exits at the open
            p = held.pop(j)
            val = p["sh"] * o[r, j]
            cash += val * (1 - p["xc"])
            sold += val
            done.append((val * (1 - p["xc"]) / p["cost"] - 1, r - p["eo"]))
        prev = cash + sum(p["sh"] * cff[r - 1, j] for j, p in held.items()) if r > 0 else cash
        cands = [i for i in by_day.get(r, []) if int(tr["j"][i]) not in held]
        for i in sorted(cands, key=lambda i: -tr["rank"][i])[: max(n_slots - len(held), 0)]:
            j = int(tr["j"][i])
            alloc = min(prev / n_slots, cash / (1 + tr["ec"][i]))
            if alloc < 0.2 * prev / n_slots:
                continue
            cash -= alloc * (1 + tr["ec"][i])
            bought += alloc
            held[j] = {
                "sh": alloc / o[r, j],
                "xo": int(tr["xo"][i]),
                "xc": float(tr["xc"][i]),
                "eo": r,
                "cost": alloc * (1 + tr["ec"][i]),
            }
        pos = sum(p["sh"] * cff[r, j] for j, p in held.items())
        eq[r], expo[r] = cash + pos, pos / (cash + pos)
    return {"eq": eq, "exposure": expo, "bought": bought, "sold": sold, "done": done}


def curve_stats(eq: np.ndarray, dates: np.ndarray) -> dict[str, float]:
    e = eq[np.isfinite(eq)]
    d = dates[np.isfinite(eq)]
    r = e[1:] / e[:-1] - 1
    yrs = (d[-1] - d[0]).astype("timedelta64[D]").astype(float) / 365.25
    return {
        "cagr": (e[-1] / e[0]) ** (1 / yrs) - 1,
        "sharpe": r.mean() / r.std(ddof=1) * np.sqrt(252) if r.std() > 0 else float("nan"),
        "mdd": float((e / np.maximum.accumulate(e) - 1).min()),
        "total": e[-1] / e[0] - 1,
    }


def selftest() -> None:
    rng = np.random.default_rng(3)
    # 1) no look-ahead: entry flags on a truncated panel equal those on the full panel
    C = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, (600, 6)), axis=0)))
    full, _ = signals(C)
    n_ent = 0
    for name, f in full.items():
        for t in (250, 350, 450, 550):
            cut, _ = signals(C.iloc[: t + 1])
            assert (cut[name][t] == f[t]).all(), f"look-ahead in {name} at {t}"
        n_ent += int(f.sum())
    assert n_ent > 50, f"too few entries to test ({n_ent})"
    # 2) the portfolio engine on a known path: one stock rising 1%/day, entry open row 3, exit open row 13, 1 slot, zero costs -> equity = (o13/o3)
    T = 30
    o = np.full((T, 2), 100.0)
    o[:, 0] = 100 * 1.01 ** np.arange(T)
    cff = o.copy()
    tr = {
        "t": np.array([2]),
        "j": np.array([0]),
        "eo": np.array([3]),
        "xo": np.array([13]),
        "rank": np.array([1.0]),
        "ec": np.array([0.0]),
        "xc": np.array([0.0]),
    }
    res = simulate(o, cff, tr, 1, 1, 1000.0)
    assert abs(res["eq"][-1] - 1000.0 * o[13, 0] / o[3, 0]) < 1e-9, res["eq"][-1]
    assert abs(res["done"][0][0] - (1.01**10 - 1)) < 1e-9
    # 3) costs: 1% entry + 1% exit cost on the same path
    tr["ec"], tr["xc"] = np.array([0.01]), np.array([0.01])
    res = simulate(o, cff, tr, 1, 1, 1000.0)
    assert abs(res["eq"][-1] - 1000.0 * (1 / 1.01) * (o[13, 0] / o[3, 0]) * 0.99) < 1e-9
    # 4) a held stock is not bought twice, and capacity N is respected
    tr2 = {
        "t": np.array([2, 2, 2]),
        "j": np.array([0, 1, 1]),
        "eo": np.array([3, 3, 4]),
        "xo": np.array([13, 13, 14]),
        "rank": np.array([1.0, 2.0, 3.0]),
        "ec": np.zeros(3),
        "xc": np.zeros(3),
    }
    res = simulate(o, cff, tr2, 1, 1, 1000.0)
    assert len(res["done"]) == 1 and abs(res["eq"][-1] - 1000.0) < 1e-9, (
        "N=1 must take only the higher-ranked stock (flat price)"
    )
    print(
        f"selftest ok: {n_ent} entries identical with/without future bars; portfolio engine exact with and without costs; capacity respected"
    )


# ----------------------------------------------------------------------------------------------- main study
def main(db: str, draws: int = 0) -> None:
    import psycopg
    import study_common as sc
    from study_common import BARS, Costs

    from algo.research import next_session_features as ns

    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8, volume::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (END,),
        ).fetchall()
        acts = conn.execute(
            "SELECT instrument_id, ex_date, kind, amount::float8 FROM corporate_action WHERE ex_date >= '2018-01-01' AND ex_date < %s",
            (END,),
        ).fetchall()
        nifty = conn.execute(
            "SELECT trade_date, close::float8 FROM index_bar_1d WHERE symbol='NIFTY 500' AND trade_date >= '2017-01-01' AND trade_date < %s ORDER BY trade_date",
            (END,),
        ).fetchall()
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "c", "v"])
    d["d"] = pd.to_datetime(d["d"])
    O, C, V = (d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "c", "v"))
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    T, S = C.shape
    o, c, v = (x.to_numpy(float) for x in (O, C, V))
    cff = C.ffill().to_numpy(float)
    _, bad = ns.corporate_action_masks(C.index.values, cols, acts)
    turn20 = (C * V).rolling(20, min_periods=15).mean()
    liquid = (turn20 / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    r0 = int(np.searchsorted(idx, np.datetime64(FIRST)))
    print(
        f"panel {T} sessions x {S} stocks, dev data to {idx[-1]}; signal days from {idx[r0]}; {sc.describe(costs)}"
    )
    ny = pd.Series({pd.Timestamp(a): b for a, b in nifty}).reindex(C.index, method="ffill")
    nm200, nret20 = ny > ny.rolling(200).mean(), ny / ny.shift(20) - 1
    nvol = ny.pct_change().rolling(20).std()
    nvol_hi = nvol > nvol.rolling(252, min_periods=120).median()
    st200 = (C > C.rolling(200, min_periods=150).mean()).to_numpy()

    sig, nxt_dn = signals(C)
    fair_cache: dict[tuple[int, int, int], float] = {}

    def fair(t: int, eo: int, xo: int) -> float:
        k = (t, eo, xo)
        if k not in fair_cache:
            r = o[xo] / o[eo] - 1
            fair_cache[k] = float(r[liquid[t] & np.isfinite(r)].mean())
        return fair_cache[k]

    z = NormalDist().inv_cdf(1 - 0.05 / 7 / 2)
    trades: dict[str, pd.DataFrame] = {}
    raw_tr: dict[str, dict] = {}
    for name in VARIANTS:
        e = sig[name] & liquid
        e[:r0] = False
        tr = build_trades(e, nxt_dn, o)
        raw_tr[name] = tr
        done = tr["xo"] < T
        t_, j_, eo, xo = (tr[k][done] for k in ("t", "j", "eo", "xo"))
        te, tx = (
            np.where(np.isfinite(a) & (a > 0), a, 1.0)
            for a in (o[eo, j_] * v[eo, j_], o[xo, j_] * v[xo, j_])
        )
        sc.ORDER_VALUE = sc.Decimal(20000)
        costs._cache.clear()
        rt = sc.vec_round_trip(costs, idx[eo], idx[xo], te, tx)
        gross = o[xo, j_] / o[eo, j_] - 1
        bm = np.array([fair(a, b, x) for a, b, x in zip(t_, eo, xo, strict=True)])
        df = pd.DataFrame(
            {
                "t": t_,
                "j": j_,
                "gross": gross,
                "net": gross - rt,
                "ex": gross - rt - bm,
                "hold": xo - eo,
            }
        )
        df["ym"] = pd.DatetimeIndex(idx[t_]).to_period("M").astype(str)
        df["year"] = pd.DatetimeIndex(idx[t_]).year
        df["nm200"], df["nret20"], df["nvol_hi"], df["st200"] = (
            nm200.to_numpy()[t_],
            (nret20 > 0).to_numpy()[t_],
            nvol_hi.to_numpy()[t_],
            st200[t_, j_],
        )
        trades[name] = df

    def cl(g: pd.DataFrame, col: str = "ex") -> tuple[float, float, float, int]:
        per = g.groupby("ym")[col].mean()
        m, se = per.mean(), per.std(ddof=1) / np.sqrt(max(len(per), 2))
        yrs = int(
            (
                g.groupby(["year", "ym"])[col]
                .mean()
                .groupby("year")
                .mean()
                .reindex(range(2020, 2025))
                > 0
            ).sum()
        )
        return m, m - z * se, m + z * se, yrs

    def line(name: str, g: pd.DataFrame) -> None:
        if len(g) < 30:
            print(f"  {name:34s} n={len(g)} (too few)")
            return
        m, lo, hi, yrs = cl(g)
        print(
            f"  {name:34s} n={len(g):6d} hold {g.hold.mean():5.1f} win {100 * (g.net > 0).mean():4.0f}% net {100 * g.net.mean():+6.2f}% median {100 * g.net.median():+6.2f}% | net excess vs fair market {100 * m:+6.2f}% [{100 * lo:+6.2f},{100 * hi:+6.2f}] yrs>0 {yrs}/5"
        )

    print(
        "\n================ C. ENTRY TIMING (trade level, next-open entry/exit, real costs, fair market, 99.3% month-clustered CI) ================"
    )
    for name in VARIANTS:
        g = trades[name]
        m, lo, hi, yrs = cl(g)
        v_ = "INCONCLUSIVE" if len(g) < 300 else ("EDGE" if lo > 0 and yrs >= 4 else "FAIL")
        line(name, g)
        print(f"  {'':34s} -> {v_}")
    print(
        "\n================ B. WINNER CONCENTRATION (net return per trade after costs) ================"
    )
    print(
        f"  {'variant':16s}{'n':>7s}{'mean%':>8s}{'median%':>9s}{'w/o top1%':>10s}{'w/o top5%':>10s}{'top10% share of net profit':>28s}{'of gross wins':>15s}  verdict"
    )
    for name in VARIANTS:
        x = np.sort(trades[name].net.to_numpy())[::-1]
        n = len(x)
        w1, w5 = x[int(np.ceil(0.01 * n)) :].mean(), x[int(np.ceil(0.05 * n)) :].mean()
        top = x[: int(np.ceil(0.10 * n))].sum()
        share = top / x.sum() if x.sum() > 0 else float("nan")
        print(
            f"  {name:16s}{n:7d}{100 * x.mean():+8.2f}{100 * np.median(x):+9.2f}{100 * w1:+10.2f}{100 * w5:+10.2f}{100 * share:>27.0f}%{100 * top / x[x > 0].sum():>14.0f}%  {'CONCENTRATED (mean w/o top 5% <= 0)' if w5 <= 0 else 'not concentrated'}"
        )
    g = trades[PRIMARY]
    print(
        f"  {PRIMARY} by year, median net %: "
        + ", ".join(
            f"{y}: {100 * s.net.median():+.2f} (mean {100 * s.net.mean():+.2f}, n{len(s)})"
            for y, s in g.groupby("year")
        )
    )
    print(
        "\n================ A. MARKET REGIME (primary variant, regime at the signal close) ================"
    )
    for title, col in (
        ("NIFTY 500 vs its 200-day average", "nm200"),
        ("NIFTY 500 20-session return", "nret20"),
        ("market volatility (20d stdev vs its 252d median)", "nvol_hi"),
        ("stock vs its own 200-day average", "st200"),
    ):
        print(f" {title}")
        lab = {
            "nm200": ("above", "below"),
            "nret20": ("rising (>0)", "falling (<=0)"),
            "nvol_hi": ("HIGH vol", "low vol"),
            "st200": ("above", "below"),
        }[col]
        line(lab[0], g[g[col].astype(bool)])
        line(lab[1], g[~g[col].astype(bool)])
    print(" 2x2: NIFTY 500 vs 200d x stock vs 200d")
    for a_, an in ((True, "Nifty above"), (False, "Nifty below")):
        for b_, bn in ((True, "stock above"), (False, "stock below")):
            line(f"{an}, {bn}", g[(g.nm200.astype(bool) == a_) & (g.st200.astype(bool) == b_)])
    print(" by year (net excess, month-clustered):")
    for y, s in g.groupby("year"):
        line(str(y), s)

    # ------------------------------------------------------------------ D portfolio
    print(
        "\n================ D. PORTFOLIO (Rs 10,00,000, equal slots, next-open fills, DB costs + slippage at slot size, daily mark-to-market) ================"
    )
    dates = idx[r0:]
    nif = ny.to_numpy()[r0:]
    nif_eq = nif / nif[0]
    bk = np.full(
        T, np.nan
    )  # monthly-rebalanced equal-weight basket of the liquid stocks, daily path
    pm = pd.DatetimeIndex(idx).to_period("M")
    level, last_m = 1.0, None
    for r in range(r0, T):
        if pm[r] != last_m:
            base = r - 1
            members = liquid[base] & np.isfinite(cff[base])
            last_m, level0, base_c = pm[r], level, cff[base]
        bk[r] = level0 * np.nanmean(cff[r, members] / base_c[members])
        level = bk[r]
    bk_eq = bk[r0:] / bk[r0]
    bn, bb = curve_stats(nif_eq, dates), curve_stats(bk_eq, dates)
    yr_of = pd.DatetimeIndex(dates).year.to_numpy()

    def by_year(eq: np.ndarray) -> str:
        out, prev = [], 1.0
        for y in range(2019, 2025):
            e = eq[yr_of == y]
            if len(e):
                out.append(f"{y}: {100 * (e[-1] / prev - 1):+.1f}%")
                prev = e[-1]
        return "  ".join(out)

    print(
        f"  benchmark NIFTY 500 (price index): CAGR {100 * bn['cagr']:+.1f}%  Sharpe {bn['sharpe']:.2f}  maxDD {100 * bn['mdd']:.1f}%   {by_year(nif_eq)}"
    )
    print(
        f"  benchmark equal-weight liquid basket, monthly rebalanced: CAGR {100 * bb['cagr']:+.1f}%  Sharpe {bb['sharpe']:.2f}  maxDD {100 * bb['mdd']:.1f}%   {by_year(bk_eq)}"
    )
    rank = turn20.to_numpy()

    def run(name: str, n_slots: int, seed: int | None = None) -> dict:
        tr = dict(raw_tr[name])
        sc.ORDER_VALUE = sc.Decimal(CAPITAL / n_slots)
        o_ = float(sc.ORDER_VALUE)
        fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731
        slip = lambda t: np.minimum(5 + 500 * o_ / np.maximum(t, 1.0), 1000) / 1e4  # noqa: E731
        costs._cache.clear()  # the schedule book stays; the charges depend on the slot size
        xo_ = np.minimum(tr["xo"], T - 1)
        tr["ec"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "BUY") for a in tr["eo"]]
        ) + slip(fl(o[tr["eo"], tr["j"]] * v[tr["eo"], tr["j"]]))
        tr["xc"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "SELL") for a in xo_]
        ) + slip(fl(o[xo_, tr["j"]] * v[xo_, tr["j"]]))
        tr["rank"] = (
            np.nan_to_num(rank[tr["t"], tr["j"]])
            if seed is None
            else np.random.default_rng(seed).random(len(tr["t"]))
        )
        res = simulate(o, cff, tr, n_slots, r0, CAPITAL)
        eq = res["eq"][r0:] / CAPITAL
        st = curve_stats(eq, dates)
        yrs = (dates[-1] - dates[0]).astype(float) / 365.25
        st.update(
            exposure=float(np.nanmean(res["exposure"][r0:])),
            turnover=(res["bought"] + res["sold"]) / 2 / CAPITAL / yrs / float(np.nanmean(eq)),
            trades=len(res["done"]),
            win=float(np.mean([r > 0 for r, _ in res["done"]])) if res["done"] else float("nan"),
            hold=float(np.mean([h for _, h in res["done"]])) if res["done"] else float("nan"),
            signals=len(tr["t"]),
            eq=eq,
        )
        return st

    def show(name: str, n_slots: int) -> None:
        st = run(name, n_slots)
        v_ = (
            "STRONG"
            if st["cagr"] > bb["cagr"] and st["sharpe"] > bb["sharpe"]
            else ("WEAK" if st["cagr"] > bn["cagr"] and st["sharpe"] > bn["sharpe"] else "FAIL")
        )
        print(
            f"  {name:13s} N={n_slots:2d}: CAGR {100 * st['cagr']:+6.1f}%  Sharpe {st['sharpe']:5.2f}  maxDD {100 * st['mdd']:6.1f}%  exposure {100 * st['exposure']:3.0f}%  turnover {st['turnover']:4.1f}x/yr  trades {st['trades']:4d} of {st['signals']} signals  win {100 * st['win']:3.0f}%  hold {st['hold']:4.1f}  -> {v_}"
        )
        print(f"  {'':13s}        {by_year(st['eq'])}")

    print(f"\n primary variant ({PRIMARY}), N = 5 / 10 / 15:")
    for n_slots in (5, 10, 15):
        show(PRIMARY, n_slots)
    print("\n all variants at N = 10:")
    for name in VARIANTS:
        if name != PRIMARY:
            show(name, 10)
    if draws:
        print(
            f"\n post-hoc luck check (NOT part of the frozen rule): same signals, same engine, N=10, signals taken in RANDOM order, {draws} draws"
        )
        for name in (PRIMARY, "within 2", "state only"):
            cg = np.array([run(name, 10, seed=k)["cagr"] for k in range(draws)])
            ref = run(name, 10)["cagr"]
            q = [100 * np.percentile(cg, p_) for p_ in (5, 25, 50, 75, 95)]
            print(
                f"  {name:12s} CAGR p5 {q[0]:+.1f}%  p25 {q[1]:+.1f}%  median {q[2]:+.1f}%  p75 {q[3]:+.1f}%  p95 {q[4]:+.1f}% | turnover-ranked run {100 * ref:+.1f}% = percentile {100 * (cg < ref).mean():.0f} | draws above NIFTY 500 {100 * (cg > bn['cagr']).mean():.0f}%, above equal-weight basket {100 * (cg > bb['cagr']).mean():.0f}%"
            )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument(
        "--draws",
        type=int,
        default=0,
        help="post-hoc: random-order portfolio draws for the luck check",
    )
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.draws)
