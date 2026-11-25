# ruff: noqa: E501, E741
"""SATS (see study_sats.py) intraday on the cached 5-minute Kite bars, 2019 to the end of development data (2026-11-25, owner question). RESEARCH ONLY.

5m = the script's Scalping preset, 15m = its Default preset (what "Auto" picks on those charts). Indicator computed on the continuous series across days, as on a chart.
MIS, long and short: signal at a bar close from 09:30 to 14:30, entry at the next bar's open, one position per signal, squared off by 15:10 (5m) / 15:15 (15m).
Exit FLIP (opposite flip, next open) or PLAN (pivot stop, 1/2/3 R in thirds, stop first, flip next open). Rs 20,000 per trade, the owner's intraday charges + slippage.
Stocks are the cached liquid set (chosen with hindsight: it flatters, if anything). t is on monthly means of the GROSS return.
usage: study_sats_intraday.py [--n 0] [--workers 3]"""

import argparse
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from intraday_lib import intraday_charges, prepare
from study_sats import PRESETS, pivots, signals, stop_price

CACHE = Path(__file__).resolve().parent.parent / "data" / "intraday5m"
ORDER = 20_000.0
CHARGES = intraday_charges(ORDER)
# name -> (5m bars per bar, preset, first signal slot, last signal slot, square-off slot)
FRAMES = {"5m": (1, "SCALPING", 2, 62, 70), "15m": (3, "DEFAULT", 0, 20, 23)}


def trade(o, h, l, c, st, e, last, side, stop):
    """Entry at o[e], last = square-off bar of that day. Returns (gross FLIP, gross PLAN or None when the open is already beyond the stop)."""
    px = o[e]
    flips = np.flatnonzero(st[e:last] != side)  # an opposite flip at a close: out at the next open
    x = e + int(flips[0]) + 1 if len(flips) else None
    flip = side * ((o[x] if x is not None else c[last]) / px - 1)
    risk = side * (px - stop)
    if not risk > 0:
        return flip, None
    left, got, k = 1.0, 0.0, 1
    for t in range(e, x if x is not None else last + 1):
        if (l[t] <= stop) if side == 1 else (h[t] >= stop):
            fill = min(o[t], stop) if side == 1 else max(o[t], stop)
            return flip, got + left * side * (fill / px - 1)
        while k <= 3 and ((h[t] >= px + k * risk) if side == 1 else (l[t] <= px - k * risk)):
            part = left / (4 - k)
            got, left, k = got + part * k * risk / px, left - part, k + 1
        if k > 3:
            return flip, got
    return flip, got + left * flip


def one_stock(path):
    O, H, L, C, V, days = prepare(np.load(path))
    rows = []
    for frame, (step, preset, w0, w1, tx) in FRAMES.items():
        shape = (len(days), 75 // step, step)
        o, c = O.reshape(shape)[:, :, 0], C.reshape(shape)[:, :, -1]
        h, l, v = H.reshape(shape).max(2), L.reshape(shape).min(2), V.reshape(shape).sum(2)
        n = o.shape[1]
        s_o, s_h, s_l, s_c, s_v = (pd.Series(a.ravel()) for a in (o, h, l, c, v))
        oo, hh, ll, cc = (x.to_numpy() for x in (s_o, s_h, s_l, s_c))
        piv = {1: pivots(s_l, False), -1: pivots(s_h, True)}
        turn = pd.Series(cc * s_v.to_numpy()).rolling(12 // step).sum().to_numpy()
        for name, adaptive in (("SuperTrend", False), ("SATS", True)):
            st, atr, *_ = signals(s_h, s_l, s_c, s_v, preset, adaptive)
            for s in np.flatnonzero(st[1:] != st[:-1]) + 1:
                day, slot = divmod(int(s), n)
                if s < 128 or not w0 <= slot <= w1:
                    continue
                side, e = int(st[s]), int(s) + 1
                price, at = piv[side]
                mult = PRESETS[preset][3]
                if side == 1:
                    stop = stop_price(ll, atr[s], price, at, s, cc[s], mult)
                else:  # the short stop is the long rule on the mirrored prices
                    stop = -stop_price(-hh, atr[s], -price, at, s, -cc[s], mult)
                flip, plan = trade(oo, hh, ll, cc, st, e, day * n + tx, side, stop)
                slip = (
                    min(5 + 500 * ORDER / max(turn[s] if np.isfinite(turn[s]) else 1.0, 1.0), 1000)
                    / 1e4
                )
                cost = CHARGES + 2 * slip
                for kind, g in (("FLIP", flip), ("PLAN", plan)):
                    if g is not None:
                        rows.append(
                            (
                                frame,
                                name,
                                "long" if side == 1 else "short",
                                kind,
                                days[day],
                                g,
                                g - cost,
                            )
                        )
    t = pd.DataFrame(rows, columns=["frame", "signal", "side", "exit", "date", "gross", "net"])
    t["month"] = pd.to_datetime(t.date).dt.to_period("M")
    t["win"] = (t.net > 0).astype(int)
    return t.groupby(["frame", "signal", "side", "exit", "month"]).agg(
        n=("net", "size"), gross=("gross", "sum"), net=("net", "sum"), wins=("win", "sum")
    )


def selftest():
    a = np.array
    # long: stop and target in one bar -> the stop wins; short mirrored: all three targets
    assert (
        abs(
            trade(
                a([100.0, 100]),
                a([140.0, 100]),
                a([80.0, 100]),
                a([100.0, 100]),
                a([1, 1]),
                0,
                1,
                1,
                90.0,
            )[1]
            + 0.10
        )
        < 1e-9
    )
    assert (
        abs(
            trade(
                a([100.0, 100]),
                a([101.0, 100]),
                a([60.0, 100]),
                a([70.0, 70]),
                a([-1, -1]),
                0,
                1,
                -1,
                110.0,
            )[1]
            - 0.20
        )
        < 1e-9
    )
    # opposite flip at a close: out at the next open
    r = trade(
        a([100.0, 101, 105]),
        a([101.0, 102, 106]),
        a([99.0, 100, 104]),
        a([100.0, 101, 105]),
        a([1, -1, -1]),
        0,
        2,
        1,
        50.0,
    )
    assert abs(r[0] - 0.05) < 1e-9 and abs(r[1] - 0.05) < 1e-9


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    selftest()
    paths = sorted(CACHE.glob("*.npz"))[: a.n or None]
    acc = None
    with Pool(a.workers) as p:
        for k, r in enumerate(p.imap_unordered(one_stock, paths)):
            acc = r if acc is None else acc.add(r, fill_value=0)
            if k % 50 == 0:
                print(f"  {k + 1}/{len(paths)} stocks", flush=True)
    print(f"charges {100 * CHARGES:.3f}% + slippage per round trip\n")
    print(
        f"{'frame':<6}{'signal':<11}{'side':<6}{'exit':<5}{'trades':>9}{'win%':>6}{'gross':>9}{'net':>9}{'t gross':>8}  net % by year"
    )
    for key, d in acc.sort_index().groupby(level=[0, 1, 2, 3]):
        d = d.droplevel([0, 1, 2, 3])
        m = d.gross / d.n
        y = d.groupby(d.index.year).sum()
        years = " ".join(f"{100 * x:+.2f}" for x in y.net / y.n)
        print(
            f"{key[0]:<6}{key[1]:<11}{key[2]:<6}{key[3]:<5}{int(d.n.sum()):>9}{100 * d.wins.sum() / d.n.sum():>6.1f}{100 * d.gross.sum() / d.n.sum():>8.3f}%{100 * d.net.sum() / d.n.sum():>8.3f}%{m.mean() / m.std() * len(m) ** 0.5:>8.2f}  {years}"
        )


if __name__ == "__main__":
    main()
