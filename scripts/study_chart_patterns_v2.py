# ruff: noqa: E501, B023, E741
"""Chart patterns + STRONG BREAKOUT + LEADING indicators (2026-11-20). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN; nothing below was tuned.

Builds on scripts/study_chart_patterns.py (same detectors, entry next open, exit close after H = 10 / 20 sessions, liquid Kite bars, real DB costs, dev data 2019-11..2024 only; v1 result: all 5 bullish patterns FAIL).
STRONG breakout, all three on the signal bar n:  volume >= 1.5 x mean of the previous 20 bars; close in the top 25% of the bar's range; true range >= 1.2 x ATR14 of the previous bar.
LEADING indicators, known BEFORE the breakout (one point each, 6 in all):
  L1 relative strength  stock 60-bar return > equal-weight market 60-bar return
  L2 volume dry-up      mean volume of the 10 bars before n <= 0.8 x mean volume of the 50 bars before those
  L3 accumulation       mean delivery % of the 10 bars before n >= the stock's own 120-bar median delivery %
  L4 squeeze            ATR14/close at n-1 <= its own 60-bar median
  L5 trend              close[n-1] > SMA50[n-1] and SMA50 rising over 10 bars
  L6 market healthy     equal-weight market index above its 50-day average
LEAD = at least 4 of the 6.
Variants (the 3 tested): STRONG | LEAD | STRONG+LEAD. Sets: ANY-BULL (the 5 bullish patterns pooled, one trade per stock-day; the primary set), each pattern alone (descriptive), and CONTROL = a plain 20-bar-high breakout with NO pattern, same filters.
SUCCESS RULE (fixed now), per variant and horizon on ANY-BULL (6 tests, so two-sided alpha 0.05/6): net excess per signal date (mean of per-date means) has CI above 0 AND positive in >=4 of 5 years 2020-24 AND >=300 trades AND net excess above the same variant's no-pattern CONTROL (the pattern must add something). <300 trades = INCONCLUSIVE. Else FAIL.
Also printed (descriptive): each of the 7 single conditions on ANY-BULL H=20, true vs false.
usage: study_chart_patterns_v2.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_chart_patterns import BULL, COOL, HORIZONS, detect  # noqa: E402

COND = ["strong", "L1", "L2", "L3", "L4", "L5", "L6"]


def features(cc, hh, ll, vv, dp) -> dict[str, np.ndarray]:  # type: ignore[no-untyped-def]
    """Per-bar conditions using only bars <= n (everything 'before' is shifted by one). L1 and L6 need the market and are added by the caller."""
    c, h, lo, v, d = (pd.Series(x) for x in (cc, hh, ll, vv, dp))
    pc = c.shift(1)
    tr = pd.concat([h - lo, (h - pc).abs(), (lo - pc).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()
    loc = (c - lo) / (h - lo).replace(0, np.nan)
    sma50 = c.rolling(50).mean()
    sq = atr / c
    out = {
        "strong": (v >= 1.5 * v.shift(1).rolling(20).mean())
        & (loc >= 0.75)
        & (tr >= 1.2 * atr.shift(1)),
        "L2": v.shift(1).rolling(10).mean() <= 0.8 * v.shift(11).rolling(50).mean(),
        "L3": d.shift(1).rolling(10).mean() >= d.shift(1).rolling(120, min_periods=60).median(),
        "L4": sq.shift(1) <= sq.shift(1).rolling(60).median(),
        "L5": (c.shift(1) > sma50.shift(1)) & (sma50.shift(1) > sma50.shift(11)),
        "brk20": c > h.shift(1).rolling(20).max(),
    }
    return {k: x.fillna(False).to_numpy(dtype=bool) for k, x in out.items()}


def selftest() -> None:
    rng = np.random.default_rng(2)
    n = 700
    cc = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    hh, ll = cc * (1 + np.abs(rng.normal(0, 0.01, n))), cc * (1 - np.abs(rng.normal(0, 0.01, n)))
    vv, dp = rng.uniform(1e5, 5e5, n), rng.uniform(0.2, 0.8, n)
    full = features(cc, hh, ll, vv, dp)
    for cut in (300, 450, 600):
        part = features(cc[: cut + 1], hh[: cut + 1], ll[: cut + 1], vv[: cut + 1], dp[: cut + 1])
        for k in full:
            assert full[k][cut] == part[k][cut], f"look-ahead in feature {k} at {cut}"
    assert all(full[k].any() for k in full), "a condition never fires on random data"
    print(
        "selftest ok: every condition is identical with and without future bars and fires sometimes"
    )


def main(db: str) -> None:
    import psycopg
    from study_common import BARS, Costs, describe, vec_round_trip

    from algo.research import next_session_features as ns

    END, FIRST = "2025-01-01", np.datetime64("2019-11-01")
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8, delivery_qty::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (END,),
        ).fetchall()
        acts = conn.execute(
            "SELECT instrument_id, ex_date, kind, amount::float8 FROM corporate_action WHERE ex_date >= '2018-01-01' AND ex_date < %s",
            (END,),
        ).fetchall()
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v", "dq"])
    d["d"] = pd.to_datetime(d["d"])
    O, H, L, C, V, DQ = (
        d.pivot(index="d", columns="iid", values=k).sort_index()
        for k in ("o", "h", "l", "c", "v", "dq")
    )
    idx, cols = C.index.values, list(C.columns)
    T, S = C.shape
    o, h, low, c, v, dq = (x.to_numpy(dtype=float) for x in (O, H, L, C, V, DQ))
    _, bad = ns.corporate_action_masks(idx, cols, acts)
    liquid = ((C * V).rolling(20, min_periods=15).mean() / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    print(f"panel {T} sessions x {S} stocks; {describe(costs)}")

    moc = np.where(liquid, c / o - 1, np.nan)
    mcc = np.full((T, S), np.nan)
    mcc[1:] = c[1:] / c[:-1] - 1
    mcc = np.where(liquid & np.isfinite(mcc), mcc, np.nan)
    with np.errstate(all="ignore"):
        m_oc, m_cc = np.nan_to_num(np.nanmean(moc, axis=1)), np.nan_to_num(np.nanmean(mcc, axis=1))
    cum = np.cumsum(np.log1p(m_cc))
    mkt = lambda e, x: np.expm1(np.log1p(m_oc[e]) + cum[x] - cum[e])  # noqa: E731
    mi = pd.Series(np.exp(cum))
    L6_day = (mi > mi.rolling(50).mean()).to_numpy()  # known at close of the day
    years = pd.DatetimeIndex(idx).year.values

    trades: list[tuple] = []
    for j in range(S):
        fin = np.nonzero(
            np.isfinite(c[:, j])
            & np.isfinite(h[:, j])
            & np.isfinite(low[:, j])
            & np.isfinite(o[:, j])
        )[0]
        if len(fin) < 260:
            continue
        cc, hh, ll, vv = c[fin, j], h[fin, j], low[fin, j], v[fin, j]
        dp = np.where(vv > 0, dq[fin, j] / np.where(vv > 0, vv, np.nan), np.nan)
        f = features(cc, hh, ll, vv, dp)
        cm = cum[fin]
        rs = np.full(len(fin), False)
        rs[60:] = np.log(cc[60:] / cc[:-60]) > cm[60:] - cm[:-60]
        f["L1"], f["L6"] = rs, L6_day[fin]
        events = detect(cc, hh, ll)
        events = {p: events[p] for p in BULL}
        ctl, last = [], -1  # control: plain 20-bar-high breakout, 20-session cooldown
        for n in np.nonzero(f["brk20"])[0]:
            if n >= 130 and n >= last + COOL:
                ctl.append(int(n))
                last = n
        events["nopattern"] = ctl
        for pat, ns_ in events.items():
            for n in ns_:
                i = fin[n]
                if idx[i] < FIRST or not liquid[i, j] or n + 1 >= len(fin) or fin[n + 1] - i > 3:
                    continue
                bits = tuple(bool(f[k][n]) for k in COND)
                for hz in HORIZONS:
                    if n + hz >= len(fin):
                        continue
                    e, x = fin[n + 1], fin[n + hz]
                    ex = c[x, j] / o[e, j] - 1 - mkt(e, x)
                    rt = vec_round_trip(
                        costs,
                        idx[[e]],
                        idx[[x]],
                        np.array([o[e, j] * v[e, j]]),
                        np.array([c[x, j] * v[x, j]]),
                    )[0]
                    trades.append((pat, hz, j, n, i, int(years[i]), ex, ex - rt, *bits))
    df = pd.DataFrame(trades, columns=["pat", "hz", "j", "n", "i", "year", "ex", "net", *COND])
    df["lead"] = df[["L1", "L2", "L3", "L4", "L5", "L6"]].sum(axis=1) >= 4
    z = NormalDist().inv_cdf(1 - 0.05 / 6 / 2)

    def stats(g: pd.DataFrame) -> tuple[float, float, float, int, int, float]:
        if len(g) < 3:
            return (np.nan, np.nan, np.nan, 0, len(g), np.nan)
        per = g.groupby("i")["net"].mean()
        m, se = per.mean(), per.std(ddof=1) / np.sqrt(len(per))
        yrs = int((g.groupby("year")["net"].mean().reindex(range(2020, 2025)) > 0).sum())
        return m, m - z * se, m + z * se, yrs, len(g), g.ex.mean()

    masks = {
        "pattern only": lambda g: g.net == g.net,
        "STRONG": lambda g: g.strong,
        "LEAD>=4": lambda g: g.lead,
        "STRONG+LEAD": lambda g: g.strong & g.lead,
    }
    anyb = df[df.pat.isin(BULL)].drop_duplicates(["j", "n", "hz"])
    ctl = df[df.pat == "nopattern"]
    print(
        f"\n{'set / variant':34s} H  trades  gross%   net%   [CI net]        yrs>0  vs control  verdict"
    )
    for name, mk_ in masks.items():
        for hz in HORIZONS:
            g, cg = anyb[anyb.hz == hz], ctl[ctl.hz == hz]
            m, lo, hi, yrs, n, gm = stats(g[mk_(g)])
            cm_ = stats(cg[mk_(cg)])[0]
            if name == "pattern only":
                v_ = "(v1 baseline)"
            else:
                v_ = (
                    "INCONCLUSIVE"
                    if n < 300
                    else ("PASS" if lo > 0 and yrs >= 4 and m > cm_ else "FAIL")
                )
            print(
                f"{'ANY-BULL ' + name:34s} {hz:2d} {n:7d} {100 * gm:+7.2f} {100 * m:+7.2f}  [{100 * lo:+.2f},{100 * hi:+.2f}]  {yrs}/5  {100 * cm_:+7.2f}    {v_}"
            )
    print("\nCONTROL (breakout with no pattern) by variant:")
    for name, mk_ in masks.items():
        for hz in HORIZONS:
            cg = ctl[ctl.hz == hz]
            m, lo, hi, yrs, n, gm = stats(cg[mk_(cg)])
            print(
                f"  {name:14s} {hz:2d} {n:7d} gross {100 * gm:+.2f}% net {100 * m:+.2f}% [{100 * lo:+.2f},{100 * hi:+.2f}] {yrs}/5"
            )
    print("\nper pattern, STRONG+LEAD, H=20 (descriptive):")
    for p in BULL:
        g = df[(df.pat == p) & (df.hz == 20)]
        m, lo, hi, yrs, n, gm = stats(g[g.strong & g.lead])
        print(
            f"  {p:16s} {n:5d} gross {100 * gm:+.2f}% net {100 * m:+.2f}% [{100 * lo:+.2f},{100 * hi:+.2f}] {yrs}/5"
        )
    print("\nsingle conditions on ANY-BULL H=20 (net%, true / false):")
    g = anyb[anyb.hz == 20]
    for k in [*COND, "lead"]:
        print(
            f"  {k:7s} true n={int(g[k].sum()):5d} {100 * g[g[k]].net.mean():+.2f}%   false n={int((~g[k]).sum()):5d} {100 * g[~g[k]].net.mean():+.2f}%"
        )
    print(
        "\nper-year net% ANY-BULL STRONG+LEAD H=20:",
        {y: round(100 * q.net.mean(), 2) for y, q in g[g.strong & g.lead].groupby("year")},
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db)
