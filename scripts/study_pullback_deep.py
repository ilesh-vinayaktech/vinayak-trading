# ruff: noqa: E501, E741
"""Pullback deep study (2026-11-20): the same four checks as study_trend_cross_deep.py, on the pullback buy-zone rule and its fundamentals variant F. RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Candidate: study_pullback_fair.py variant F (net +1.10% [+0.007,+2.19], 4/5 years on the fair benchmark, exit modelled AT the trigger close). Rules unchanged:
  REGIME close > SMA200 and SMA200 > SMA200 20 sessions earlier; BUY zone EMA50 <= close <= EMA20, EMA20 > EMA50, close 5%..10% below its 60-session high close, RSI14 < 50; F = point-in-time fundamentals (last 4 quarters PAT sum > 0 and the latest quarter above the
  same quarter a year earlier); G = S&P 500 above its 200-day average and VIX below its trailing 252-day 90th percentile (last US close before the signal day); exit signal = first close below 0.97 x EMA50, or below the highest close since entry minus 3 x ATR14, or the 60th session; one trade per stock at a time.
STRICTER THAN THE ORIGINAL on purpose: entry = OPEN of the session after the signal; the exit signal is known only at a close, so exit = OPEN of the next session (the original sold AT the trigger close). DB costs + slippage (order Rs 20,000 for trade statistics; capital / N for the portfolio).
Market = the mean buy-and-hold return of the stocks liquid on the signal day over the trade's own open->open window (fair); intervals clustered by signal month. Universe: liquid (20-day turnover >= Rs 5 crore), outside +-25/+22 sessions of a price-changing corporate action. Signal days 2019-11-01 .. 2024-12-31; DEV DATA ONLY (the 2025+ holdout is not read).
C  VARIANTS A (regime only), F, G, FG and CONTROL "FC" = regime + F true, NO pullback needed: one staggered entry per stock every 20th session (session index mod 20 = stock index mod 20) while not in a trade, same exit rule. FC answers: does the pullback entry add anything beyond
   buying a fundamentally sound uptrend stock on an arbitrary day?  Descriptive buckets inside F: pullback depth (5-7.5% / 7.5-10%), RSI (<40 / 40-50), distance of the close above EMA50 (<2% / >=2%).
   F TRADE-LEVEL EDGE (all required): net excess 95% month-clustered CI above 0; >=4 of 5 years 2020-24 positive; >=300 trades; mean net without the top 5% of trades > 0; F's net excess above FC's.
B  WINNERS: mean, median, mean without the top 1% / 5%, share of net profit from the top 10% of trades, win rate (variants A, F, G, FG, FC).
A  REGIME (variant F, regime at the signal close): NIFTY 500 above/below its 200-day average; NIFTY 500 20-session return >0 / <=0; market volatility (20-day stdev of NIFTY 500 returns vs its trailing 252-day median); G true/false. (Stock vs its own 200-day average does not apply: the rule requires it above.)
D  PORTFOLIO: Rs 10,00,000, N = 5 / 10 / 15 equal slots (previous-close equity / N), no second position in a held stock, next-open fills, DB charges + slippage at the slot size, daily mark-to-market, idle cash earns 0.
   Signals are taken in RANDOM order (no ranking skill assumed): the PRIMARY result is the MEDIAN over 100 random-order draws (p5 / p95 shown), F at N = 5/10/15; A, G, FG, FC at N = 10 with 40 draws. Benchmarks over the same days: NIFTY 500 price index and a monthly-rebalanced equal-weight basket of the liquid stocks.
   PORTFOLIO VERDICT per N: STRONG = median CAGR and median Sharpe above the equal-weight basket's; WEAK = above NIFTY 500's CAGR and Sharpe only; else FAIL.
OVERALL: F is a candidate for a formal holdout only if the trade-level EDGE holds AND the portfolio verdict is at least WEAK at 2 of 3 N. Anything else = not a demonstrated edge.
usage: study_pullback_deep.py [--db URL] [--draws N] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_trend_cross_deep import curve_stats, simulate  # noqa: E402

FIRST, END, MAXHOLD, CAPITAL = "2019-11-01", "2025-01-01", 60, 1_000_000.0
VARS = ["A", "F", "G", "FG", "FC"]


def indicators(cc: np.ndarray, hh: np.ndarray, ll: np.ndarray) -> tuple[np.ndarray, ...]:
    s = pd.Series(cc)
    ema20, ema50 = (s.ewm(span=n, adjust=False).mean().to_numpy() for n in (20, 50))
    pc = np.r_[np.nan, cc[:-1]]
    atr = (
        pd.Series(np.maximum.reduce([hh - ll, np.abs(hh - pc), np.abs(ll - pc)]))
        .rolling(14)
        .mean()
        .to_numpy()
    )
    sma = s.rolling(200, min_periods=150).mean().to_numpy()
    hi60 = s.rolling(60).max().to_numpy()
    dl = s.diff()
    rs = (
        dl.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        / (-dl.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    )
    return ema20, ema50, atr, sma, hi60, (100 - 100 / (1 + rs)).to_numpy()


def flags(cc: np.ndarray, ind: tuple[np.ndarray, ...]) -> tuple[np.ndarray, np.ndarray]:
    """(regime, pullback) per bar, each using only bars <= that bar."""
    ema20, ema50, _, sma, hi60, rsi = ind
    regime = np.zeros(len(cc), bool)
    regime[20:] = (cc[20:] > sma[20:]) & (sma[20:] > sma[:-20])
    dd = 1 - cc / hi60
    with np.errstate(invalid="ignore"):
        band = (
            (ema50 <= cc)
            & (cc <= ema20)
            & (ema20 > ema50)
            & (dd >= 0.05)
            & (dd <= 0.10)
            & (rsi < 50)
        )
    return regime, regime & band


def exit_scan(cc: np.ndarray, ema50: np.ndarray, atr: np.ndarray, e: int) -> int | None:
    """Index of the exit SIGNAL bar for a trade entered at bar e, or None if the data ends first."""
    top = cc[e]
    for k in range(e, min(e + MAXHOLD, len(cc) - 1) + 1):
        top = max(top, cc[k])
        if cc[k] < 0.97 * ema50[k] or cc[k] < top - 3 * atr[k]:
            return k
    return e + MAXHOLD if e + MAXHOLD <= len(cc) - 1 else None


def selftest() -> None:
    rng = np.random.default_rng(5)
    cc = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, 900)))
    hh, ll = cc * 1.004, cc * 0.996
    full = flags(cc, indicators(cc, hh, ll))
    n_sig = int(full[1].sum())
    for t in (300, 450, 600, 800):
        cut = flags(cc[: t + 1], indicators(cc[: t + 1], hh[: t + 1], ll[: t + 1]))
        assert cut[0][t] == full[0][t] and cut[1][t] == full[1][t], f"look-ahead at {t}"
    assert n_sig > 5, f"only {n_sig} pullback bars on the random walk"
    # exit rules on crafted paths
    flat = np.full(200, 100.0)
    i_ = indicators(flat, flat, flat)
    assert exit_scan(flat, i_[1], i_[2], 100) == 160, "flat price must time-exit at e+60"
    assert exit_scan(flat, i_[1], i_[2], 150) is None, (
        "a trade the data cannot finish is unfinished"
    )
    path = np.r_[np.linspace(100, 200, 120), 200 * 0.97 ** np.arange(1, 81)]  # rises then falls
    ip = indicators(path, path, path)
    k = exit_scan(path, ip[1], ip[2], 100)
    assert k is not None and 120 <= k < 160, (
        f"drop must trigger the stop soon after the peak, got {k}"
    )
    assert path[k] < max(path[100 : k + 1]) - 3 * ip[2][k] or path[k] < 0.97 * ip[1][k]
    print(
        f"selftest ok: pullback/regime flags identical with/without future bars ({n_sig} pullback bars); exit rule: time stop at e+60, unfinished at data end, stop after a fall (bar {k})"
    )


def main(db: str, draws: int, sel: bool = False) -> None:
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
        glob = conn.execute(
            "SELECT symbol, day, close::float8 FROM global_daily WHERE symbol IN ('SP500','VIXUS') AND day < %s ORDER BY day",
            (END,),
        ).fetchall()
        fil = conn.execute(
            "SELECT f.instrument_id, f.period_end, f.basis, min(f.filed_at AT TIME ZONE 'Asia/Kolkata')::date, max(x.value)::float8"
            " FROM fundamental_filing f JOIN fundamental_fact x USING (filing_id) WHERE x.metric='pat' AND x.scope='QUARTER' AND f.instrument_id IS NOT NULL GROUP BY 1,2,3"
        ).fetchall()
        nifty = conn.execute(
            "SELECT trade_date, close::float8 FROM index_bar_1d WHERE symbol='NIFTY 500' AND trade_date >= '2017-01-01' AND trade_date < %s ORDER BY trade_date",
            (END,),
        ).fetchall()
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    d["d"] = pd.to_datetime(d["d"])
    O, H, L, C, V = (
        d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
    )
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    T, S = C.shape
    o, h, low, c, v = (x.to_numpy(float) for x in (O, H, L, C, V))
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
    nm200, nret20 = (ny > ny.rolling(200).mean()).to_numpy(), (ny / ny.shift(20) - 1 > 0).to_numpy()
    nv = ny.pct_change().rolling(20).std()
    nvol_hi = (nv > nv.rolling(252, min_periods=120).median()).to_numpy()
    g = pd.DataFrame(glob, columns=["sym", "day", "c"])
    g["day"] = pd.to_datetime(g["day"])
    sp, vx = (g[g.sym == s_].set_index("day")["c"] for s_ in ("SP500", "VIXUS"))
    sp_ok = (sp > sp.rolling(200).mean()).astype(float).where(sp.rolling(200).mean().notna())
    vx_ok = (
        (vx < vx.rolling(252).quantile(0.9))
        .astype(float)
        .where(vx.rolling(252).quantile(0.9).notna())
    )
    gl = pd.concat([sp_ok.rename("sp"), vx_ok.rename("vx")], axis=1).dropna()
    gl_ok = ((gl.sp == 1) & (gl.vx == 1)).astype(float)
    gpos = np.searchsorted(gl_ok.index.values, C.index.values, side="left") - 1
    glob_ok = np.where(gpos >= 0, gl_ok.to_numpy()[np.clip(gpos, 0, None)], 0.0) > 0
    fq: dict[int, dict] = {}
    for iid, pe, basis, filed, pat in fil:
        q = fq.setdefault(iid, {})
        cur = q.get(pe)
        if cur is None or (basis == "CONSOLIDATED" and cur[2] != "CONSOLIDATED"):
            q[pe] = (pat, filed, basis)
    fund_sorted = {
        iid: sorted((pe, vv[0], pd.Timestamp(vv[1])) for pe, vv in q.items())
        for iid, q in fq.items()
    }

    def fund_ok(iid: int, t: np.datetime64) -> bool:
        qs = [x for x in fund_sorted.get(iid, []) if x[2] < pd.Timestamp(t)]
        if len(qs) < 5 or sum(x[1] for x in qs[-4:]) <= 0:
            return False
        pe, pat, _ = qs[-1]
        prior = [x for x in qs if abs((pd.Timestamp(pe) - pd.Timestamp(x[0])).days - 365) <= 10]
        return bool(prior) and pat > prior[-1][1]

    def fund_cov(iid: int, t: np.datetime64) -> bool:
        return sum(1 for x in fund_sorted.get(iid, []) if x[2] < pd.Timestamp(t)) >= 5

    t20 = turn20.to_numpy()
    fair_cache: dict[tuple[int, int, int], float] = {}

    def fair(t: int, eo: int, xo: int) -> float:
        k = (t, eo, xo)
        if k not in fair_cache:
            r = o[xo] / o[eo] - 1
            fair_cache[k] = float(r[liquid[t] & np.isfinite(r)].mean())
        return fair_cache[k]

    # ---------------- trades: pullback signals (variants A/F/G/FG) and the FC control
    rec: list[dict] = []
    for j in range(S):
        fin = np.nonzero(
            np.isfinite(c[:, j])
            & np.isfinite(h[:, j])
            & np.isfinite(low[:, j])
            & np.isfinite(o[:, j])
        )[0]
        if len(fin) < 260:
            continue
        cc, hh, ll = c[fin, j], h[fin, j], low[fin, j]
        ind = indicators(cc, hh, ll)
        ema20, ema50, atr, sma, hi60, rsi = ind
        regime, pull = flags(cc, ind)
        for kind in ("pull", "ctl"):
            busy = -1
            for n in range(210, len(fin) - 1):
                i = fin[n]
                if i < busy or i < r0 or not liquid[i, j]:
                    continue
                if kind == "pull":
                    if not pull[n]:
                        continue
                elif (
                    not regime[n]
                    or (i % 20) != (j % 20)
                    or (not sel and not fund_ok(cols[j], idx[i]))
                ):
                    continue
                e = n + 1
                if fin[e] - i > 3:
                    continue
                k = exit_scan(cc, ema50, atr, e)
                xo = T if (k is None or k + 1 > len(fin) - 1) else int(fin[k + 1])
                if xo < T and not np.isfinite(o[xo, j]):
                    continue
                rec.append(
                    {
                        "kind": kind,
                        "t": int(i),
                        "j": j,
                        "eo": int(fin[e]),
                        "xo": xo,
                        "F": fund_ok(cols[j], idx[i]),
                        "cov": fund_cov(cols[j], idx[i]),
                        "turn": float(t20[i, j] / 1e7),
                        "G": bool(glob_ok[i]),
                        "depth": float(1 - cc[n] / hi60[n]),
                        "rsi": float(rsi[n]),
                        "dist": float(cc[n] / ema50[n] - 1),
                    }
                )
                busy = xo if xo < T else T + 1
    R = pd.DataFrame(rec)
    sets: dict[str, pd.DataFrame] = {
        "A": R[R.kind == "pull"],
        "F": R[(R.kind == "pull") & R.F],
        "G": R[(R.kind == "pull") & R.G],
        "FG": R[(R.kind == "pull") & R.F & R.G],
        "FC": R[R.kind == "ctl"],
    }
    if sel:  # post-hoc audit: does the fundamentals filter pick stocks by PROFIT, or by which stocks have history in the database?
        pl, ct = R[R.kind == "pull"], R[R.kind == "ctl"]
        sets = {
            "pullback | NO fundamentals history": pl[~pl["cov"]],
            "pullback | history, profit rule FAILS": pl[pl["cov"] & ~pl.F],
            "pullback | history, profit rule PASSES (=F)": pl[pl.F],
            "random day | NO fundamentals history": ct[~ct["cov"]],
            "random day | history, profit rule FAILS": ct[ct["cov"] & ~ct.F],
            "random day | history, profit rule PASSES (=FC)": ct[ct.F],
        }
    print(
        "signals:",
        {k_: len(x_) for k_, x_ in sets.items()},
        "| still open at the end:",
        {k_: int((x_.xo >= T).sum()) for k_, x_ in sets.items()},
    )

    sc.ORDER_VALUE = sc.Decimal(20000)
    costs._cache.clear()
    z = NormalDist().inv_cdf(0.975)
    trades: dict[str, pd.DataFrame] = {}
    for name, x_ in sets.items():
        x_ = x_[x_.xo < T]
        eo, xo, t_, j_ = (x_[k_].to_numpy() for k_ in ("eo", "xo", "t", "j"))
        te, tx = (
            np.where(np.isfinite(a) & (a > 0), a, 1.0)
            for a in (o[eo, j_] * v[eo, j_], o[xo, j_] * v[xo, j_])
        )
        rt = sc.vec_round_trip(costs, idx[eo], idx[xo], te, tx)
        gross = o[xo, j_] / o[eo, j_] - 1
        bm = np.array([fair(a, b, x) for a, b, x in zip(t_, eo, xo, strict=True)])
        df = x_.reset_index(drop=True).assign(
            gross=gross, net=gross - rt, ex=gross - rt - bm, hold=xo - eo
        )
        df["ym"] = pd.DatetimeIndex(idx[t_]).to_period("M").astype(str)
        df["year"] = pd.DatetimeIndex(idx[t_]).year
        df["nm200"], df["nret20"], df["nvol_hi"] = nm200[t_], nret20[t_], nvol_hi[t_]
        trades[name] = df

    def cl(x_: pd.DataFrame) -> tuple[float, float, float, int]:
        per = x_.groupby("ym")["ex"].mean()
        m, se = per.mean(), per.std(ddof=1) / np.sqrt(max(len(per), 2))
        yrs = int(
            (
                x_.groupby(["year", "ym"])["ex"]
                .mean()
                .groupby("year")
                .mean()
                .reindex(range(2020, 2025))
                > 0
            ).sum()
        )
        return m, m - z * se, m + z * se, yrs

    def line(name: str, x_: pd.DataFrame) -> None:
        if len(x_) < 30:
            print(f"  {name:36s} n={len(x_)} (too few)")
            return
        m, lo, hi, yrs = cl(x_)
        print(
            f"  {name:36s} n={len(x_):6d} hold {x_.hold.mean():5.1f} win {100 * (x_.net > 0).mean():4.0f}% net {100 * x_.net.mean():+6.2f}% median {100 * x_.net.median():+6.2f}% | net excess vs fair market {100 * m:+6.2f}% [{100 * lo:+6.2f},{100 * hi:+6.2f}] yrs>0 {yrs}/5"
        )

    if sel:
        print(
            "\n================ DATA-SELECTION CHECK (post-hoc; next-open entry AND exit, real costs, fair market, 95% month-clustered CI) ================"
        )
        for name, df_ in trades.items():
            line(name, df_)
            print(
                f"  {'':36s} median 20d turnover Rs {df_.turn.median():.1f} cr; share of signals with history by year: "
                + ", ".join(f"{y}: {100 * s_['cov'].mean():.0f}%" for y, s_ in df_.groupby("year"))
            )
        allr = pd.concat([trades[k_].assign(grp=k_.split(" | ")[0]) for k_ in trades])

        def dci(x_: pd.DataFrame, y_: pd.DataFrame) -> str:
            d_ = (x_.groupby("ym")["ex"].mean() - y_.groupby("ym")["ex"].mean()).dropna()
            m_, se_ = d_.mean(), d_.std(ddof=1) / np.sqrt(len(d_))
            return f"{100 * m_:+.2f}% [{100 * (m_ - z * se_):+.2f},{100 * (m_ + z * se_):+.2f}] over {len(d_)} months"

        k_ = list(trades)
        print(" DIFFERENCES in net excess (month-matched, 95% month-clustered CI):")
        print(
            f"  profit rule effect INSIDE covered stocks, pullback entries   (passes - fails): {dci(trades[k_[2]], trades[k_[1]])}"
        )
        print(
            f"  profit rule effect INSIDE covered stocks, random-day entries (passes - fails): {dci(trades[k_[5]], trades[k_[4]])}"
        )
        print(
            f"  coverage effect, pullback entries   (covered failing profit rule - uncovered): {dci(trades[k_[1]], trades[k_[0]])}"
        )
        print(
            f"  coverage effect, random-day entries (covered failing profit rule - uncovered): {dci(trades[k_[4]], trades[k_[3]])}"
        )
        print(" share of ALL regime signals that have fundamentals history, by year:")
        for gname in ("pullback", "random day"):
            x_ = allr[allr.grp == gname]
            print(
                f"  {gname:11s}",
                ", ".join(
                    f"{y}: {100 * s_['cov'].mean():.0f}% of {len(s_)}"
                    for y, s_ in x_.groupby("year")
                ),
            )
        return

    print(
        "\n================ C. VARIANTS AND CONTROL (next-open entry AND exit, real costs, fair market, 95% month-clustered CI) ================"
    )
    for name in VARS:
        line(
            {
                "A": "A regime + pullback",
                "F": "F (+ fundamentals)  <- candidate",
                "G": "G (+ global)",
                "FG": "FG",
                "FC": "CONTROL FC: regime + F, no pullback",
            }[name],
            trades[name],
        )
    f_ = trades["F"]
    print(" buckets inside F (descriptive):")
    line("depth 5-7.5%", f_[f_.depth < 0.075])
    line("depth 7.5-10%", f_[f_.depth >= 0.075])
    line("RSI < 40", f_[f_.rsi < 40])
    line("RSI 40-50", f_[f_.rsi >= 40])
    line("close < 2% above EMA50", f_[f_.dist < 0.02])
    line("close >= 2% above EMA50", f_[f_.dist >= 0.02])
    print(
        "\n================ B. WINNER CONCENTRATION (net return per trade after costs) ================"
    )
    print(
        f"  {'variant':8s}{'n':>7s}{'win%':>6s}{'mean%':>8s}{'median%':>9s}{'w/o top1%':>10s}{'w/o top5%':>10s}{'top10% share of net profit':>28s}  verdict"
    )
    conc = {}
    for name in VARS:
        x = np.sort(trades[name].net.to_numpy())[::-1]
        n = len(x)
        w1, w5 = x[int(np.ceil(0.01 * n)) :].mean(), x[int(np.ceil(0.05 * n)) :].mean()
        sh = x[: int(np.ceil(0.10 * n))].sum() / x.sum() if x.sum() > 0 else float("nan")
        conc[name] = w5
        print(
            f"  {name:8s}{n:7d}{100 * (x > 0).mean():6.0f}{100 * x.mean():+8.2f}{100 * np.median(x):+9.2f}{100 * w1:+10.2f}{100 * w5:+10.2f}{100 * sh:>27.0f}%  {'CONCENTRATED (mean w/o top 5% <= 0)' if w5 <= 0 else 'not concentrated'}"
        )
    print(
        "  F by year (mean / median net %): "
        + ", ".join(
            f"{y}: {100 * s_.net.mean():+.2f} / {100 * s_.net.median():+.2f} (n{len(s_)})"
            for y, s_ in f_.groupby("year")
        )
    )
    print(
        "\n================ A. MARKET REGIME (variant F, state at the signal close) ================"
    )
    for title, col, lab in (
        ("NIFTY 500 vs its 200-day average", "nm200", ("above", "below")),
        ("NIFTY 500 20-session return", "nret20", ("rising (>0)", "falling (<=0)")),
        ("market volatility", "nvol_hi", ("HIGH vol", "low vol")),
        ("US market healthy (S&P > 200d and VIX not extreme)", "G", ("healthy", "not healthy")),
    ):
        print(f" {title}")
        line(lab[0], f_[f_[col].astype(bool)])
        line(lab[1], f_[~f_[col].astype(bool)])
    print(" by year:")
    for y, s_ in f_.groupby("year"):
        line(str(y), s_)

    # ---------------- D. portfolio
    print(
        "\n================ D. PORTFOLIO (Rs 10,00,000, equal slots, random-order signals, next-open fills, DB costs + slippage at slot size, daily mark-to-market) ================"
    )
    dates = idx[r0:]
    nif = ny.to_numpy()[r0:]
    nif_eq = nif / nif[0]
    bk = np.full(T, np.nan)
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
    yrs_span = (dates[-1] - dates[0]).astype(float) / 365.25
    print(
        f"  benchmark NIFTY 500: CAGR {100 * bn['cagr']:+.1f}%  Sharpe {bn['sharpe']:.2f}  maxDD {100 * bn['mdd']:.1f}%   |   equal-weight liquid basket (monthly rebalanced): CAGR {100 * bb['cagr']:+.1f}%  Sharpe {bb['sharpe']:.2f}  maxDD {100 * bb['mdd']:.1f}%"
    )

    def prepare(name: str, n_slots: int) -> dict:
        x_ = sets[name]
        tr = {k_: x_[k_].to_numpy() for k_ in ("t", "j", "eo", "xo")}
        sc.ORDER_VALUE = sc.Decimal(CAPITAL / n_slots)
        o_ = float(sc.ORDER_VALUE)
        fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731
        slip = lambda tt: np.minimum(5 + 500 * o_ / np.maximum(tt, 1.0), 1000) / 1e4  # noqa: E731
        costs._cache.clear()
        xo_ = np.minimum(tr["xo"], T - 1)
        tr["ec"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "BUY") for a in tr["eo"]]
        ) + slip(fl(o[tr["eo"], tr["j"]] * v[tr["eo"], tr["j"]]))
        tr["xc"] = np.array(
            [costs.charges(pd.Timestamp(idx[a]).date(), "SELL") for a in xo_]
        ) + slip(fl(o[xo_, tr["j"]] * v[xo_, tr["j"]]))
        return tr

    def one(tr: dict, n_slots: int, seed: int) -> dict:
        tr = dict(tr)
        tr["rank"] = np.random.default_rng(seed).random(len(tr["t"]))
        res = simulate(o, cff, tr, n_slots, r0, CAPITAL)
        eq = res["eq"][r0:] / CAPITAL
        st = curve_stats(eq, dates)
        st.update(
            exposure=float(np.nanmean(res["exposure"][r0:])),
            turnover=(res["bought"] + res["sold"]) / 2 / CAPITAL / yrs_span / float(np.nanmean(eq)),
            trades=len(res["done"]),
            win=float(np.mean([r > 0 for r, _ in res["done"]])) if res["done"] else float("nan"),
            eq=eq,
        )
        return st

    def by_year(eq: np.ndarray) -> str:
        out, prev = [], 1.0
        for y in range(2019, 2025):
            e_ = eq[yr_of == y]
            if len(e_):
                out.append(f"{y}: {100 * (e_[-1] / prev - 1):+.1f}%")
                prev = e_[-1]
        return "  ".join(out)

    verdicts = {}

    def show(name: str, n_slots: int, n_draws: int) -> str:
        tr = prepare(name, n_slots)
        sts = [one(tr, n_slots, s_) for s_ in range(n_draws)]
        cg, sh, dd = (np.array([s_[k_] for s_ in sts]) for k_ in ("cagr", "sharpe", "mdd"))
        mid = sts[int(np.argsort(cg)[len(cg) // 2])]
        med_c, med_s = float(np.median(cg)), float(np.median(sh))
        v_ = (
            "STRONG"
            if med_c > bb["cagr"] and med_s > bb["sharpe"]
            else ("WEAK" if med_c > bn["cagr"] and med_s > bn["sharpe"] else "FAIL")
        )
        print(
            f"  {name:3s} N={n_slots:2d} ({n_draws} draws): CAGR median {100 * med_c:+6.1f}% (p5 {100 * np.percentile(cg, 5):+.1f}, p95 {100 * np.percentile(cg, 95):+.1f})  Sharpe median {med_s:4.2f}  maxDD median {100 * np.median(dd):6.1f}%  exposure {100 * mid['exposure']:3.0f}%  turnover {mid['turnover']:4.1f}x/yr  trades {mid['trades']:4d} of {len(tr['t'])} signals  draws above NIFTY {100 * (cg > bn['cagr']).mean():3.0f}% / above basket {100 * (cg > bb['cagr']).mean():3.0f}%  -> {v_}"
        )
        print(f"      median-draw by year: {by_year(mid['eq'])}")
        return v_

    for n_slots in (5, 10, 15):
        verdicts[n_slots] = show("F", n_slots, draws)
    for name in ("A", "G", "FG", "FC"):
        show(name, 10, max(int(draws // 2.5), 10))

    # ---------------- overall
    m, lo, hi, yrs = cl(f_)
    edge = len(f_) >= 300 and lo > 0 and yrs >= 4 and conc["F"] > 0 and m > cl(trades["FC"])[0]
    ok_n = sum(v_ in ("STRONG", "WEAK") for v_ in verdicts.values())
    print(
        f"\nOVERALL (frozen rule): trade-level EDGE for F: {'YES' if edge else 'NO'} (net excess {100 * m:+.2f}% [{100 * lo:+.2f},{100 * hi:+.2f}], years>0 {yrs}/5, w/o top 5% {100 * conc['F']:+.2f}%, FC control {100 * cl(trades['FC'])[0]:+.2f}%); portfolio at least WEAK at {ok_n} of 3 N"
    )
    print(
        "  -> "
        + (
            "candidate for a formal holdout submission"
            if edge and ok_n >= 2
            else "NOT a demonstrated edge"
        )
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--draws", type=int, default=100)
    ap.add_argument(
        "--selection-check",
        action="store_true",
        help="post-hoc: split signals by fundamentals coverage and the profit rule",
    )
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.draws, a.selection_check)
