# ruff: noqa: E501, B023, E741
"""Base patterns with a buy-stop and a base-low stop (2026-11-24). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN; nothing below was tuned.

Four owner patterns, daily bars, liquid Kite bars, real DB costs, dev data 2019-11..2024 only (holdout untouched).
Signal bar n (uses bars <= n only). The setup gives TRIGGER (top of the range) and STOP (low of the range). A buy-stop order rests for 10 sessions n+1..n+10:
  filled on the first day f with high >= TRIGGER at max(open, TRIGGER); cancelled if a day trades below STOP before the trigger, or if the fill price is already <= STOP.
  exit: STOP (at STOP, or at the open if it gaps below; a fill-day touch of STOP counts as stopped, the conservative reading), else the close of the 40th session after f.
  risk filter: (fill - STOP)/fill <= 15%. One signal per stock per 10 sessions.
Excess = trade return minus the equal-weight liquid market over the same days (entry-day open->close, then close->close; approximate for intraday fills/stops).
P1 TIGHT   last 3 confirmed pivot-high swings contract: d1 (P1 high to lowest low before P2) 12-35%, d2 <= 0.7 d1, d3 (P3 high to lowest low since) <= 0.7 d2 and <= 8%; P1..n <= 80 bars;
           close > SMA50; mean volume of last 5 bars <= 0.7 x mean of the 50 before. TRIGGER = high of the range since P3, STOP = low of the range since P3.
P2 FLAT    window W in (15, 25, 40) sessions: range (maxH-minL)/maxH <= 15%, close >= 0.9 x maxH, prior run: close[n-W] >= 1.30 x lowest low of the 60 bars before. TRIGGER = maxH, STOP = minL.
P3 CUP     left rim pivot high a, right rim pivot high b (30-120 bars apart, within 5%), rise into a >= 25% over 80 bars, cup depth 12-35%, cup low in the middle half;
           handle (b..n, 5-25 bars) depth 3-12% of rim, handle low in the upper half of the cup. TRIGGER = right rim high, STOP = handle low.
P4 PULLBACK uptrend (EMA21 > EMA50, EMA50 rising over 10 bars, close > EMA50); low[n] <= 1.01 x EMA21 or EMA50; depth from the 20-bar high 4-15%; mean volume of last 3 bars <= 0.8 x mean of the 20 before.
           TRIGGER = high[n], STOP = lowest low of the last 3 bars. Also run WITHOUT the volume condition (P4b) to see whether lighter volume matters.
CONTROLS (same orders and exits, no pattern): A = close > SMA50, TRIGGER = 20-bar high, STOP = 15-bar low (for P1-P3);  B = uptrend as P4 but no touch/volume, TRIGGER = high[n], STOP = 3-bar low (for P4).
SUCCESS RULE (fixed now), per pattern: net excess per signal date (mean of per-date means) with CI above 0 (two-sided alpha 0.05/4) AND positive in >=4 of 5 years 2020-24 AND >=300 trades AND net excess above its control. <300 trades = INCONCLUSIVE. Else FAIL.
Also printed: win rate, mean/median R (R = (exit-fill)/(fill-STOP)), share stopped out, mean days held.
usage: study_base_patterns.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from algo.market.base_patterns import MAXRISK, VALID  # noqa: E402
from algo.market.base_patterns import detect as _detect  # noqa: E402

HOLD = 40
PATS = ("tight", "flat", "cup", "pullback", "pullback_novol", "ctl_a", "ctl_b")
Sig = tuple[int, float, float]  # n, trigger, stop


def detect(cc, hh, ll, vv) -> dict[str, list[Sig]]:  # type: ignore[no-untyped-def]
    """The shared detector (algo.market.base_patterns) with the study's controls, without the pattern start."""
    return {
        k: [s[:3] for s in v]
        for k, v in _detect(cc, hh, ll, vv, controls=True).items()
        if k in PATS
    }


def selftest() -> None:
    rng = np.random.default_rng(3)
    n = 900
    cc = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, n)))
    hh, ll = cc * (1 + np.abs(rng.normal(0, 0.01, n))), cc * (1 - np.abs(rng.normal(0, 0.01, n)))
    vv = rng.uniform(1e5, 5e5, n)
    full = detect(cc, hh, ll, vv)
    for cut in (400, 600, 800):
        part = detect(cc[: cut + 1], hh[: cut + 1], ll[: cut + 1], vv[: cut + 1])
        for k in full:
            a = [s for s in full[k] if s[0] <= cut]
            assert a == part[k], f"look-ahead in {k} at {cut}"
    assert full["ctl_a"] and full["ctl_b"], "controls never fire on random data"
    # hand-made flat base: strong run, then 25 sideways sessions inside a ~9% band
    run = np.linspace(40, 100, 200)
    side = 100 + 4 * np.sin(np.arange(25) / 2.0)
    c = np.concatenate([np.full(60, 40.0), run, side])
    h, lo, v = c + 0.5, c - 0.5, np.full(len(c), 1e5)
    got = detect(c, h, lo, v)["flat"]
    assert got, "flat base fixture not found"
    n0, trig, stop = got[0]
    assert (
        trig == h[n0 - 14 : n0 + 1].max()
        or trig == h[n0 - 24 : n0 + 1].max()
        or trig == h[n0 - 39 : n0 + 1].max()
    )
    assert stop < trig
    # simulate: a gap through the stop exits at the open, a clean run exits on day HOLD
    n_ = 10
    o_ = np.full(80, 100.0)
    h_, l_, c_ = o_ + 1, o_ - 1, o_.copy()
    h_[n_ + 1] = 103  # trigger 102 hit on day 11
    r = simulate((n_, 102.0, 95.0), o_, h_, l_, c_, 79)
    assert r and r[:2] == (11, 11 + HOLD) and not r[4], r
    o2, l2 = o_.copy(), l_.copy()
    o2[15], l2[15] = 90.0, 89.0
    r = simulate((n_, 102.0, 95.0), o2, h_, l2, c_, 79)
    assert r and r[1] == 15 and r[3] == 90.0 and r[4], r
    print(
        "selftest ok: no look-ahead, controls fire, flat-base fixture found, stop/gap/time exits behave"
    )


def simulate(sig: Sig, o, h, lo, c, hz_end) -> tuple | None:  # type: ignore[no-untyped-def]
    """One order on a stock's valid-bar arrays. Returns (fill_pos, exit_pos, fill_px, exit_px, stopped), or None."""
    n, trig, stop = sig
    f = None
    for d in range(n + 1, min(n + VALID, hz_end) + 1):
        if h[d] >= trig:
            f = d
            break
        if lo[d] < stop:
            return None
    if f is None:
        return None
    fill = max(o[f], trig)
    if fill <= stop or (fill - stop) / fill > MAXRISK:
        return None
    if lo[f] <= stop:  # touched the stop on the fill day: stopped (conservative)
        return f, f, fill, stop, True
    last = min(f + HOLD, hz_end)
    for d in range(f + 1, last + 1):
        if o[d] <= stop:
            return f, d, fill, o[d], True
        if lo[d] <= stop:
            return f, d, fill, stop, True
    if f + HOLD > hz_end:
        return None  # not enough history to finish the trade
    return f, last, fill, c[last], False


def main(db: str) -> None:
    import psycopg
    from study_common import BARS, Costs, describe, vec_round_trip

    from algo.research import next_session_features as ns

    END, FIRST = "2025-01-01", np.datetime64("2019-11-01")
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
    idx, cols = C.index.values, list(C.columns)
    T, S = C.shape
    o, h, low, c, v = (x.to_numpy(dtype=float) for x in (O, H, L, C, V))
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
    years = pd.DatetimeIndex(idx).year.values

    trades: list[tuple] = []
    for j in range(S):
        fin = np.nonzero(
            np.isfinite(c[:, j])
            & np.isfinite(h[:, j])
            & np.isfinite(low[:, j])
            & np.isfinite(o[:, j])
            & np.isfinite(v[:, j])
        )[0]
        if len(fin) < 260:
            continue
        so, sh, sl, sc, sv = o[fin, j], h[fin, j], low[fin, j], c[fin, j], v[fin, j]
        for pat, sigs in detect(sc, sh, sl, sv).items():
            for sg in sigs:
                i = fin[sg[0]]
                if (
                    idx[i] < FIRST
                    or not liquid[i, j]
                    or sg[0] + 1 >= len(fin)
                    or fin[sg[0] + 1] - i > 3
                ):
                    continue
                r = simulate(sg, so, sh, sl, sc, len(fin) - 1)
                if r is None:
                    continue
                f, x, fill, px, stopped = r
                e, xi = fin[f], fin[x]
                gross = px / fill - 1
                ex = gross - mkt(e, xi)
                rt = vec_round_trip(
                    costs,
                    idx[[e]],
                    idx[[xi]],
                    np.array([fill * v[e, j]]),
                    np.array([px * v[xi, j]]),
                )[0]
                R = (px - fill) / (fill - sg[2])
                trades.append(
                    (pat, j, i, int(years[i]), gross, ex, ex - rt, gross - rt, R, stopped, x - f)
                )
    df = pd.DataFrame(
        trades,
        columns=["pat", "j", "i", "year", "gross", "ex", "net", "abs_net", "R", "stopped", "days"],
    )
    z = NormalDist().inv_cdf(1 - 0.05 / 4 / 2)

    def stats(g: pd.DataFrame) -> tuple[float, float, float, int, int]:
        if len(g) < 3:
            return (np.nan, np.nan, np.nan, 0, len(g))
        per = g.groupby("i")["net"].mean()
        m, se = per.mean(), per.std(ddof=1) / np.sqrt(len(per))
        yrs = int((g.groupby("year")["net"].mean().reindex(range(2020, 2025)) > 0).sum())
        return m, m - z * se, m + z * se, yrs, len(g)

    ctl = {
        "tight": "ctl_a",
        "flat": "ctl_a",
        "cup": "ctl_a",
        "pullback": "ctl_b",
        "pullback_novol": "ctl_b",
        "ctl_a": None,
        "ctl_b": None,
    }
    print(
        f"\n{'pattern':15s} trades  net-excess%  [CI]            yrs>0  control%  verdict       win%  meanR  medR  stopped%  days"
    )
    for p in PATS:
        g = df[df.pat == p]
        m, lo_, hi, yrs, n = stats(g)
        if n == 0:
            print(f"{p:15s} {n:6d}  no trades")
            continue
        cm = stats(df[df.pat == ctl[p]])[0] if ctl[p] else np.nan
        if ctl[p] is None:
            v_ = "(control)"
        elif p == "pullback_novol":
            v_ = "(descriptive)"
        else:
            v_ = (
                "INCONCLUSIVE"
                if n < 300
                else ("PASS" if lo_ > 0 and yrs >= 4 and m > cm else "FAIL")
            )
        print(
            f"{p:15s} {n:6d}  {100 * m:+8.2f}  [{100 * lo_:+.2f},{100 * hi:+.2f}]  {yrs}/5  {100 * cm:+8.2f}  {v_:13s} {100 * (g.abs_net > 0).mean():4.0f} {g.R.mean():+6.2f} {g.R.median():+5.2f} {100 * g.stopped.mean():6.0f}  {g.days.mean():5.1f}"
        )
    print("\nabsolute net % per trade (not market-adjusted) and per-year net-excess %:")
    for p in PATS:
        g = df[df.pat == p]
        if len(g):
            print(
                f"  {p:15s} abs net {100 * g.abs_net.mean():+.2f}%  years { {y: round(100 * q.net.mean(), 2) for y, q in g.groupby('year')} }"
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
