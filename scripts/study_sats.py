# ruff: noqa: E501, E741
"""TradingView "Self-Aware Trend System" v1.17.3 (WillyAlgoTrader) on NSE daily bars (2026-11-25, owner question). RESEARCH ONLY, development data only (Kite bars before the holdout start).

Ported from the Pine source (owner's copy, models.txt) at its DEFAULT inputs: source close, TQI with the ATR-balance volatility factor, asymmetric smoothed bands, ratchet relaxation 0.5, character flip, pivot stop capped at 4 ATR, fixed 1/2/3 R in thirds, stop first, 100-bar timeout, flip exit, no re-entry / breakeven / entry filters / auto-calibration.
Presets: SWING is what "Auto" picks on a daily chart (ATR 21, width 2.5, efficiency 30, stop 2.0); CUSTOM is the input defaults (13, 2.0, 20, 1.5).
Not ported: tick rounding, the minimum-risk-in-ticks check.
Long only (delivery), liquid stocks (20-day turnover >= Rs 5 cr, 252 sessions), signal at a close, bought at the next open (the script's "Next bar open" model; flip/timeout exits also next open), entries from 2020, DB cost per round trip.
"chart" rows are the script's own default model (fill at the signal close, zero cost): what its dashboard would show. Not tradable as is.
Rows: SATS vs plain SuperTrend (same engine, adaptive parts off); exit FLIP (sell flip) or PLAN (stop/targets); SATS split by the script's adaptive score grade.
excess = trade gross return minus the mean return of all liquid stocks bought and sold at the same two opens (PLAN intrabar exits are compared to the close of the last fill day). t is on monthly means.
usage: study_sats.py [--db URL] [--selftest]"""

import argparse
import json
import os
import sys
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from study_common import BARS, Costs, describe, flat_cost

PRESETS = {
    "SWING": (21, 2.5, 30, 2.0),
    "CUSTOM": (13, 2.0, 20, 1.5),
    "SCALPING": (10, 1.5, 14, 1.0),  # Auto up to 5-minute charts
    "DEFAULT": (14, 2.0, 20, 1.5),  # Auto from above 5 minutes to 4 hours
}  # atr, width, efficiency window, stop ATRs


def ramp(v, lo, hi):
    return np.clip((v - lo) / (hi - lo), 0.0, 1.0)


def signals(h, l, c, v, preset, adaptive):
    """Per-bar arrays of one stock (pandas in, numpy out). Every value uses only bars up to and including that bar."""
    atr_len, width, er_len, _ = PRESETS[preset]
    pc = c.shift()
    tr = np.maximum(h - l, np.maximum((h - pc).abs(), (l - pc).abs())).fillna(h - l)
    seeded = tr.copy()  # Pine's ta.atr: starts from the plain mean of the first atr_len ranges
    seeded.iloc[: atr_len - 1] = np.nan
    if len(tr) >= atr_len:
        seeded.iloc[atr_len - 1] = tr.iloc[:atr_len].mean()
    atr = seeded.ewm(alpha=1 / atr_len, adjust=False).mean()
    ratio = (atr / atr.rolling(100).mean()).fillna(1.0)
    d = c.diff()
    er = (
        ((c - c.shift(er_len)).abs() / d.abs().rolling(er_len).sum())
        .replace(np.inf, 0)
        .fillna(0)
        .clip(0, 1)
    )
    hi, lo = h.rolling(20).max(), l.rolling(20).min()
    pos = ((c - lo) / (hi - lo).replace(0, np.nan)).fillna(0.5)
    up_share, dn_share = (
        (d > 0).rolling(10).sum().fillna(0) / 10,
        (d < 0).rolling(10).sum().fillna(0) / 10,
    )
    win = c - c.shift(10)
    mom = np.where(win > 0, up_share, np.where(win < 0, dn_share, 0.0))
    vol = np.where(ratio < 1, ramp(ratio, 0.5, 1.0), 1 - ramp(ratio, 1.3, 2.2))
    struct = ((pos - 0.5).abs() * 2).clip(0, 1)
    tqi = (0.35 * er + 0.20 * vol + 0.25 * struct + 0.20 * mom).clip(0, 1).to_numpy()
    net = c - c.shift(er_len)
    up_part = pos.clip(0, 1) * 0.25 + up_share * 0.20
    dn_part = (1 - pos).clip(0, 1) * 0.25 + dn_share * 0.20
    up_q = (((er.where(net > 0, 0)) * 0.35 + up_part) / 0.80).clip(0, 1).to_numpy()
    dn_q = (((er.where(net < 0, 0)) * 0.35 + dn_part) / 0.80).clip(0, 1).to_numpy()

    cc, a = c.to_numpy(float), atr.to_numpy(float)
    n = len(cc)
    trend = np.ones(n, int)
    lower = upper = lcore = ucore = lanch = uanch = np.nan
    am = pm = np.nan
    start = 0
    bands = np.full((2, n), np.nan)  # lower, upper
    for t in range(n):
        prev = trend[t - 1] if t else 1
        sym = width * (1 - 0.4 + 0.4 * (0.6 + 0.8 * (1 - tqi[t]) ** 1.5)) if adaptive else width
        ar = sym * (1 - 0.5 * tqi[t] * 0.3) if adaptive else sym
        pr = sym * (1 + 0.5 * tqi[t] * 0.4) if adaptive else sym
        am = ar if np.isnan(am) else am * 0.85 + ar * 0.15
        pm = pr if np.isnan(pm) else pm * 0.85 + pr * 0.15
        lw = (am if prev == 1 else pm) * a[t]
        uw = (pm if prev == 1 else am) * a[t]
        lraw, uraw = cc[t] - lw, cc[t] + uw
        llive = t >= 2 and trend[t - 1] == 1 and trend[t - 2] == 1
        ulive = t >= 2 and trend[t - 1] == -1 and trend[t - 2] == -1
        # comparisons with nan are False, as in Pine
        lhold = bool(t and cc[t - 1] > lower and lraw <= lcore)
        uhold = bool(t and cc[t - 1] < upper and uraw >= ucore)
        flip_up = prev == -1 and cc[t] > upper
        flip_dn = prev == 1 and cc[t] < lower
        if adaptive and t >= 5 and t - start >= 5:
            side, other = (up_q[t], dn_q[t]) if prev == 1 else (dn_q[t], up_q[t])
            if other > 0.55 and side < 0.25:
                flip_dn = flip_dn or (prev == 1 and cc[t] < cc[t - 5])
                flip_up = flip_up or (prev == -1 and cc[t] > cc[t - 5])
        lcore = lcore if lhold else lraw
        ucore = ucore if uhold else uraw
        lanch = lanch if lhold and llive else lw
        uanch = uanch if uhold and ulive else uw
        relax = 0.5 if adaptive else 0.0
        lrel = relax * max(0.0, lw - lanch) if llive and np.isfinite(lw - lanch) else 0.0
        urel = relax * max(0.0, uw - uanch) if ulive and np.isfinite(uw - uanch) else 0.0
        lower, upper = max(lraw, lcore - lrel), min(uraw, ucore + urel)
        bands[:, t] = lower, upper
        trend[t] = 1 if flip_up else -1 if flip_dn else prev
        if trend[t] != prev:
            start = t
    return trend, a, er.to_numpy(), bands


def pivots(x, high):
    """Last confirmed 3/3 pivot at each bar: (price, bar of the pivot)."""
    s = x if high else -x
    centre = s.shift(3)
    is_p = (centre >= s.rolling(7).max()) & (centre > s.rolling(3).max())
    price = x.shift(3).where(is_p).ffill()
    where = pd.Series(np.arange(len(x)) - 3.0, index=x.index).where(is_p).ffill()
    return price.to_numpy(float), where.to_numpy(float)


def grades(h, l, c, v, preset, trend, atr, er, flips, bands):
    """The script's adaptive grade (0 A+ .. 3 C, -1 ungraded) of every flip: score ranked against the previous 100 flips."""
    rsi_len = 21 if preset == "SWING" else 14
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / rsi_len, adjust=False, min_periods=rsi_len).mean()
    dn = (-d).clip(lower=0).ewm(alpha=1 / rsi_len, adjust=False, min_periods=rsi_len).mean()
    rsi = (100 - 100 / (1 + up / dn)).to_numpy()
    std = v.rolling(20).std(ddof=0)
    volz = ((v - v.rolling(20).mean()) / std.replace(0, np.nan)).to_numpy()
    plo, plo_at = pivots(l, False)
    phi, phi_at = pivots(h, True)
    cc = c.to_numpy(float)
    hist, out = [], {}
    for t in flips:
        buy = trend[t] == 1
        move = (cc[t] - cc[t - 3]) * (1 if buy else -1)
        r = rsi[t] if buy else 100 - rsi[t]
        score = 17 * ramp(move / atr[t], 0.2, 1.5) + 17 * ramp(er[t], 0.10, 0.50)
        score += 17 * ramp(r, 45, 60) * (1 - ramp(r, 65, 70))
        top = 67.0
        if np.isfinite(volz[t]):
            score, top = score + 17 * ramp(volz[t], 0, 2), top + 17
        piv, at = (plo[t], plo_at[t]) if buy else (phi[t], phi_at[t])
        if t - at <= 100 and (piv < cc[t] if buy else piv > cc[t]):
            score, top = score + 16 - 10 * ramp(abs(cc[t] - piv) / atr[t], 0, 1.5), top + 16
        depth = cc[t] - bands[1, t - 1] if buy else bands[0, t - 1] - cc[t]
        score += 16 * ramp(max(0.0, np.nan_to_num(depth)) / atr[t], 0, 1)
        score = 100 * np.nan_to_num(score) / top
        if len(hist) >= 20:
            rank = (
                100
                * (sum(x < score for x in hist) + 0.5 * sum(x == score for x in hist))
                / len(hist)
            )
            out[t] = 0 if rank >= 80 else 1 if rank >= 60 else 2 if rank >= 40 else 3
        else:
            out[t] = -1
        hist = [*hist, score][-100:]
    return out


def stop_price(l, atr, piv, piv_at, s, close, mult):
    """Long stop at the signal bar: the lower of pivot low (or bar low) and entry, minus the buffer, never more than the cap away."""
    base = piv[s] if s - piv_at[s] <= 100 and piv[s] < close else l[s]
    return max(min(base - mult * atr, close - mult * atr), close - max(4.0, mult) * atr)


def plan_trade(o, h, l, c, st, s, e, px, stop, next_open):
    """Entry px at bar e (signal bar s). Returns (gross return, last fill row, sold at that row's open?, R multiple) or None while open."""
    risk = px - stop
    tps, left, got = [px + k * risk for k in (1, 2, 3)], 1.0, 0.0

    def done(extra, row, at_open):
        g = got + extra
        return g, row, at_open, g * px / risk

    for t in range(e, len(c)):
        if l[t] <= stop:  # stop wins a bar that touches both; a gap fills at the open
            return done(left * (min(o[t], stop) / px - 1), t, False)
        while tps and h[t] >= tps[0]:
            part = left / len(tps)
            got, left = got + part * (tps.pop(0) / px - 1), left - part
        if not tps:
            return done(0.0, t, False)
        if st[t] == -1 or t - s >= 100:  # flip or timeout at this close
            if not next_open:
                return done(left * (c[t] / px - 1), t, False)
            return done(left * (o[t + 1] / px - 1), t + 1, True) if t + 1 < len(c) else None
    return None


def selftest():
    rng = np.random.default_rng(1)
    c = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 600))))
    h, l, v = c * 1.01, c * 0.99, pd.Series(rng.integers(1000, 9000, 600).astype(float))
    for adaptive in (True, False):
        full = signals(h, l, c, v, "SWING", adaptive)[0]
        cut = signals(h[:450], l[:450], c[:450], v[:450], "SWING", adaptive)[0]
        assert np.array_equal(cut, full[:450]), "look-ahead"
        assert {-1, 1} <= set(full)
    a = np.array
    # one bar hits both the stop and a target: the stop wins
    r = plan_trade(a([100.0]), a([120.0]), a([80.0]), a([100.0]), a([1]), 0, 0, 100.0, 90.0, True)
    assert r is not None and abs(r[0] + 0.10) < 1e-9 and abs(r[3] + 1) < 1e-9
    # all three targets in one bar: thirds at 1/2/3 R
    r = plan_trade(a([100.0]), a([140.0]), a([99.0]), a([130.0]), a([1]), 0, 0, 100.0, 90.0, True)
    assert r is not None and abs(r[0] - 0.20) < 1e-9 and abs(r[3] - 2) < 1e-9
    # stop: no pivot -> bar low minus buffer; far pivot -> capped at 4 ATR
    nan = a([np.nan])
    assert stop_price(a([98.0]), 2.0, nan, nan, 0, 100.0, 2.0) == 94.0
    assert stop_price(a([98.0]), 2.0, a([50.0]), a([0.0]), 0, 100.0, 2.0) == 92.0
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    selftest()
    if a.selftest:
        return
    if not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    lock = Path(__file__).resolve().parents[1] / "config/research_holdout.json"
    end = json.loads(lock.read_text())["holdout_start"]  # the holdout is never read
    with psycopg.connect(a.db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (end,),
        ).fetchall()
        print(describe(Costs(conn)))
    cost = flat_cost(a.db)
    df = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    O, H, L, C, V = (df.pivot(index="d", columns="iid", values=k).sort_index() for k in "ohlcv")
    turnover = (C * V).rolling(20, min_periods=15).mean() / 1e7
    liq = ((turnover >= 5.0) & (C.notna().cumsum() >= 252)).to_numpy()
    o, close = O.to_numpy(float), C.to_numpy(float)
    dates = pd.DatetimeIndex(C.index)
    first = int(np.argmax(dates.year >= 2020))

    @cache
    def market(e, x, at_open):
        """Equal-weight liquid basket (liquid at the signal close), buy open e, sell open x (or close x)."""
        end_px = o[x] if at_open else close[x]
        pick = liq[e - 1]
        return float(np.nanmean(end_px[pick] / o[e][pick] - 1))

    trades, chart = {}, {}
    for j, iid in enumerate(C.columns):
        if not liq[:, j].any():
            continue
        rowsj = np.flatnonzero(C[iid].notna().to_numpy())  # this stock's own sessions
        h, l, c, v, op = (X[iid].iloc[rowsj].reset_index(drop=True) for X in (H, L, C, V, O))
        hh, ll, cc, oo = (x.to_numpy(float) for x in (h, l, c, op))
        piv, piv_at = pivots(l, False)
        for preset in ("SWING", "CUSTOM"):  # the daily-chart presets
            for name, adaptive in (("SuperTrend", False), ("SATS", True)):
                st, atr, er, bands = signals(h, l, c, v, preset, adaptive)
                flips = [int(t) for t in np.flatnonzero(st[1:] != st[:-1]) + 1 if t >= 128]
                grade = grades(h, l, c, v, preset, st, atr, er, flips, bands) if adaptive else {}
                for s in flips:
                    e = s + 1
                    if st[s] != 1 or e >= len(cc) or rowsj[s] < first - 1 or not liq[rowsj[s], j]:
                        continue
                    if rowsj[e] != rowsj[s] + 1:  # no trade on the next session
                        continue
                    labels = [name]
                    if adaptive and grade[s] >= 0:
                        labels.append("SATS A/A+" if grade[s] <= 1 else "SATS B/C")
                    stop = stop_price(ll, atr[s], piv, piv_at, s, cc[s], PRESETS[preset][3])
                    p = plan_trade(oo, hh, ll, cc, st, s, s + 1, cc[s], stop, False)
                    # the script settles from the bar after the signal; the signal bar is the fill bar only
                    if p:
                        chart.setdefault((preset, name), []).append((p[3], p[0]))
                    out = {}
                    sells = np.flatnonzero(st[e:] == -1)
                    if len(sells) and e + sells[0] + 1 < len(cc):
                        x = e + sells[0] + 1
                        out["FLIP"] = (oo[x] / oo[e] - 1, x, True)
                    # next-open model: cancelled when the open leaves under 25% of the planned risk
                    if oo[e] - stop >= 0.25 * (cc[s] - stop):
                        p = plan_trade(oo, hh, ll, cc, st, s, e, oo[e], stop, True)
                        if p:
                            out["PLAN"] = p[:3]
                    for kind, (g, x, at_open) in out.items():
                        mk = market(int(rowsj[e]), int(rowsj[x]), at_open)
                        row = (dates[rowsj[e]], g - cost, g - mk, x - e)
                        for lab in labels:
                            trades.setdefault((preset, lab, kind), []).append(row)

    print(f"\ncost {100 * cost:.2f}% a round trip; trades still open at the end are dropped\n")
    print("chart model (fill at signal close, zero cost, what the dashboard shows)")
    for key, rows in sorted(chart.items()):
        r = np.array(rows)
        print(
            f"  {key[0]:<7}{key[1]:<11} trades {len(r):>6}  win {100 * (r[:, 0] > 0).mean():.1f}%  avg R {r[:, 0].mean():+.3f}  avg {100 * r[:, 1].mean():+.2f}%"
        )
    print(
        f"\n{'preset':<7}{'signal':<11}{'exit':<5}{'trades':>8}{'win%':>6}{'net avg':>9}{'net med':>9}{'hold':>6}{'excess':>8}{'t':>6}  excess % by year 2020+"
    )
    for key in sorted(trades, key=lambda k: (k[0], k[2], k[1])):
        t = pd.DataFrame(trades[key], columns=["d", "net", "ex", "hold"])
        m = t.groupby(t.d.dt.to_period("M")).ex.mean()
        tstat = m.mean() / m.std() * len(m) ** 0.5
        yr = " ".join(f"{100 * x:+.2f}" for x in t.groupby(t.d.dt.year).ex.mean())
        print(
            f"{key[0]:<7}{key[1]:<11}{key[2]:<5}{len(t):>8}{100 * (t.net > 0).mean():>6.1f}{100 * t.net.mean():>8.2f}%{100 * t.net.median():>8.2f}%{t.hold.mean():>6.1f}{100 * t.ex.mean():>7.2f}%{tstat:>6.2f}  {yr}"
        )


if __name__ == "__main__":
    main()
