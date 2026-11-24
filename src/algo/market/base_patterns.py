# ruff: noqa: E501, B023
"""Base patterns with a buy-stop above the range and a stop under it (tight base, flat base, cup with handle, pullback to the 21/50 EMA). One detector for the
screener, the stock notes and the chart. Rules were frozen for `scripts/study_base_patterns.py` (2026-11-24); that study found NO edge over the market after costs,
so these are shapes to look at, not signals. Pure: lists of floats in, findings out; the decision at bar n uses bars <= n only (pivots only once K bars old)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

K, COOL, VALID, MAXRISK, FIRST = 5, 10, 10, 0.15, 130
BULL_KINDS = (
    "tight",
    "cup",
    "pullback",
    "flag",
    "double_bottom",
    "asc_triangle",
    "sym_triangle",
)  # what the product shows; "flat" is still detected for the study but not shown
# the bearish twin of a bullish shape is the same detector run on the mirror image of the prices (1 / price): a break DOWN through the trigger, stop ABOVE
MIRROR = {
    "cup": "inv_cup",
    "flag": "bear_flag",
    "double_bottom": "double_top",
    "asc_triangle": "desc_triangle",
    "sym_triangle": "sym_triangle_dn",
}
BEAR_KINDS = tuple(MIRROR.values())
KINDS = (*BULL_KINDS, *BEAR_KINDS)
STUDY = ("tight", "flat", "cup", "pullback")
CONTROLS = ("ctl_a", "ctl_b")  # the study's no-pattern controls; never shown to a user
LABEL = {
    "tight": "Tight base",
    "flat": "Flat base",
    "cup": "Cup with handle",
    "pullback": "Pullback to 21/50 EMA",
    "flag": "Bull flag",
    "double_bottom": "Double bottom",
    "asc_triangle": "Ascending triangle",
    "sym_triangle": "Symmetrical triangle",
    "inv_cup": "Inverted cup with handle",
    "bear_flag": "Bear flag",
    "double_top": "Double top",
    "desc_triangle": "Descending triangle",
    "sym_triangle_dn": "Symmetrical triangle (down)",
}
Lines = tuple[
    tuple[tuple[int, float], ...], ...
]  # polylines to draw: each a run of (bar index, price) points
Sig = tuple[
    int, float, float, int, Lines
]  # signal bar, trigger (top of the range), stop (low of the range), first bar of the pattern, the shape's lines


def pivots(x: NDArray[Any], high: bool) -> NDArray[Any]:
    """Indexes i where x[i] is the extreme of x[i-K..i+K] (first one on ties). Known only at i+K."""
    out = []
    for i in range(K, len(x) - K):
        w = x[i - K : i + K + 1]
        if x[i] == (w.max() if high else w.min()) and (w == x[i]).argmax() == K:
            out.append(i)
    return np.array(out, dtype=int)


def _ma(x: NDArray[Any], w: int) -> NDArray[Any]:
    return pd.Series(x).rolling(w).mean().to_numpy()


def detect(
    cc: NDArray[Any],
    hh: NDArray[Any],
    ll: NDArray[Any],
    vv: NDArray[Any],
    *,
    first: int = FIRST,
    controls: bool = False,
) -> dict[str, list[Sig]]:
    """Signals per pattern from bar `first` on (never before bar 130, the longest look-back). `controls` adds the study's two no-pattern controls."""
    T = len(cc)
    ph, pl = pivots(hh, True), pivots(ll, False)
    sma50 = _ma(cc, 50)
    ema21 = pd.Series(cc).ewm(span=21, adjust=False).mean().to_numpy()
    ema50 = pd.Series(cc).ewm(span=50, adjust=False).mean().to_numpy()
    vm5, vm3 = _ma(vv, 5), _ma(vv, 3)
    names = (*KINDS, "flat", "pullback_novol", *(CONTROLS if controls else ()))
    out: dict[str, list[Sig]] = {p: [] for p in names}
    last = dict.fromkeys(names, -(10**9))

    def add(
        p: str, n: int, trig: float, stop: float, start: int, geo: Callable[[], Lines] | None = None
    ) -> None:
        if (
            p in out
            and n >= last[p] + COOL
            and 0 < stop < trig
            and (trig - stop) / trig <= MAXRISK / (1 - MAXRISK)
        ):
            out[p].append((n, float(trig), float(stop), start, geo() if geo else ()))
            last[p] = n

    for n in range(max(first, FIRST), T):
        up = cc[n] > sma50[n]
        P = ph[: np.searchsorted(ph, n - K, side="right")]
        if up:  # control A
            add("ctl_a", n, hh[n - 19 : n + 1].max(), ll[n - 14 : n + 1].min(), n - 19)
        trend = ema21[n] > ema50[n] and ema50[n] > ema50[n - 10] and cc[n] > ema50[n]
        if trend:
            add("ctl_b", n, hh[n], ll[n - 2 : n + 1].min(), n - 2)
            touch = ll[n] <= 1.01 * ema21[n] or ll[n] <= 1.01 * ema50[n]
            depth = 1 - cc[n] / hh[n - 19 : n + 1].max()
            if touch and 0.04 <= depth <= 0.15:
                s3 = ll[n - 2 : n + 1].min()
                add("pullback_novol", n, hh[n], s3, n - 2)
                if vm3[n] <= 0.8 * vv[n - 22 : n - 2].mean():
                    add(
                        "pullback",
                        n,
                        hh[n],
                        s3,
                        n - 2,
                        lambda: (
                            (
                                (
                                    n - 19 + int(hh[n - 19 : n + 1].argmax()),
                                    float(hh[n - 19 : n + 1].max()),
                                ),
                                (n, float(ll[n])),
                            ),
                        ),
                    )
        if up and len(P) >= 3:  # tight base: three contracting swings
            p1, p2, p3 = P[-3], P[-2], P[-1]
            if n - p1 <= 80 and n - p3 >= 3:
                d1 = 1 - ll[p1 : p2 + 1].min() / hh[p1]
                d2 = 1 - ll[p2 : p3 + 1].min() / hh[p2]
                d3 = 1 - ll[p3 : n + 1].min() / hh[p3]
                if (
                    0.12 <= d1 <= 0.35
                    and d2 <= 0.7 * d1
                    and d3 <= 0.7 * d2
                    and d3 <= 0.08
                    and vm5[n] <= 0.7 * vv[n - 55 : n - 5].mean()
                ):
                    q1, q2, q3 = (
                        int(a + ll[a : b + 1].argmin()) for a, b in ((p1, p2), (p2, p3), (p3, n))
                    )
                    add(
                        "tight",
                        n,
                        hh[p3 : n + 1].max(),
                        ll[p3 : n + 1].min(),
                        int(p1),
                        lambda: (
                            tuple(
                                (int(i), float(x))
                                for i, x in (
                                    (p1, hh[p1]),
                                    (q1, ll[q1]),
                                    (p2, hh[p2]),
                                    (q2, ll[q2]),
                                    (p3, hh[p3]),
                                    (q3, ll[q3]),
                                )
                            ),
                        ),
                    )
        for W in (15, 25, 40):  # flat base
            mx, mn = hh[n - W + 1 : n + 1].max(), ll[n - W + 1 : n + 1].min()
            if (
                (mx - mn) / mx <= 0.15
                and cc[n] >= 0.9 * mx
                and cc[n - W] >= 1.30 * ll[n - W - 60 : n - W].min()
            ):
                add("flat", n, mx, mn, n - W + 1)
                break
        if up:  # bull flag still inside its flag: pole >= 20% in 15 bars, tight flag of 5-15 bars
            for fl in range(5, 16):
                w0 = n - fl
                if w0 < 17:
                    continue
                pole_l, pole_h = ll[w0 - 15 : w0].min(), hh[w0 - 15 : w0].max()
                top, bot = hh[w0 : n + 1].max(), ll[w0 : n + 1].min()
                if (
                    ll[w0 - 15 : w0].argmin() < hh[w0 - 15 : w0].argmax()
                    and pole_h / pole_l >= 1.2
                    and top <= 1.03 * pole_h
                    and top - bot <= 0.12 * pole_h
                    and bot >= pole_h - 0.5 * (pole_h - pole_l)
                ):
                    xs = np.arange(w0, n + 1)
                    fu, fl_ = np.polyfit(xs, hh[w0 : n + 1], 1), np.polyfit(xs, ll[w0 : n + 1], 1)
                    pole = (
                        (w0 - 15 + int(ll[w0 - 15 : w0].argmin()), float(pole_l)),
                        (w0 - 15 + int(hh[w0 - 15 : w0].argmax()), float(pole_h)),
                    )
                    add(
                        "flag",
                        n,
                        top,
                        bot,
                        w0 - 15,
                        lambda: (
                            pole,
                            ((w0, float(np.polyval(fu, w0))), (n, float(np.polyval(fu, n)))),
                            ((w0, float(np.polyval(fl_, w0))), (n, float(np.polyval(fl_, n)))),
                        ),
                    )
                    break
        Lo = pl[: np.searchsorted(pl, n - K, side="right")]
        if up and len(Lo) >= 2:  # double bottom, neckline not yet broken
            l1, l2 = Lo[-2], Lo[-1]
            neck = hh[l1 : l2 + 1].max()
            if (
                15 <= l2 - l1 <= 60
                and abs(ll[l2] / ll[l1] - 1) <= 0.03
                and neck >= 1.08 * max(ll[l1], ll[l2])
                and ll[l1] <= 0.9 * hh[max(0, l1 - 60) : l1 + 1].max()
                and n - l2 <= 30
                and hh[l2 + 1 : n + 1].max() <= neck * 1.0001
            ):
                pk = int(l1 + hh[l1 : l2 + 1].argmax())
                add(
                    "double_bottom",
                    n,
                    neck,
                    min(ll[l1], ll[l2]),
                    int(l1),
                    lambda: (
                        ((int(l1), float(ll[l1])), (pk, float(hh[pk])), (int(l2), float(ll[l2]))),
                        ((int(l1), float(neck)), (n, float(neck))),
                    ),
                )
        if len(P) >= 2 and len(Lo) >= 2:  # triangles, price still inside
            h1, h2, l1, l2 = P[-2], P[-1], Lo[-2], Lo[-1]
            lo_start = int(min(h1, l1))
            if (
                up
                and abs(hh[h2] / hh[h1] - 1) <= 0.015
                and h2 - h1 >= 8
                and ll[l2] >= 1.02 * ll[l1]
                and 15 <= n - lo_start <= 80
                and n - max(h2, l2) <= 40
                and hh[max(h2, l2) + 1 : n + 1].max() <= max(hh[h1], hh[h2]) * 1.0001
            ):
                top_ = float(max(hh[h1], hh[h2]))
                rise = (ll[l2] - ll[l1]) / (l2 - l1)
                add(
                    "asc_triangle",
                    n,
                    top_,
                    ll[l2],
                    lo_start,
                    lambda: (
                        ((int(h1), top_), (n, top_)),
                        ((int(l1), float(ll[l1])), (n, float(ll[l1] + rise * (n - l1)))),
                    ),
                )
            if (
                h2 - h1 >= 5
                and l2 - l1 >= 5
                and hh[h2] < 0.99 * hh[h1]
                and ll[l2] > 1.01 * ll[l1]
                and 20 <= n - lo_start <= 80
                and n - max(h2, l2) <= 40
            ):
                su, sl = (hh[h2] - hh[h1]) / (h2 - h1), (ll[l2] - ll[l1]) / (l2 - l1)
                upper_n, lower_n = hh[h1] + su * (n - h1), ll[l1] + sl * (n - l1)
                w0_ = hh[h1] + su * (lo_start - h1) - (ll[l1] + sl * (lo_start - l1))
                if up and 0 < upper_n - lower_n <= 0.6 * w0_ and lower_n <= cc[n] <= upper_n:
                    add(
                        "sym_triangle",
                        n,
                        upper_n,
                        lower_n,
                        lo_start,
                        lambda: (
                            ((int(h1), float(hh[h1])), (n, float(upper_n))),
                            ((int(l1), float(ll[l1])), (n, float(lower_n))),
                        ),
                    )
        for bi in range(
            len(P) - 1, max(len(P) - 4, 0), -1
        ):  # cup with handle: right rim among the last 3 confirmed pivot highs
            b = P[bi]
            if not 5 <= n - b <= 25:
                continue
            for a in P[:bi][::-1]:
                if b - a > 120:
                    break
                if b - a < 30 or abs(hh[b] / hh[a] - 1) > 0.05:
                    continue
                rim = max(hh[a], hh[b])
                seg = ll[a : b + 1]
                lowi = a + int(seg.argmin())
                cup_d = 1 - seg.min() / rim
                hl = ll[b : n + 1].min()
                if (
                    0.12 <= cup_d <= 0.35
                    and a + (b - a) / 4 <= lowi <= a + 3 * (b - a) / 4
                    and hh[a] >= 1.25 * ll[max(0, a - 80) : a].min()
                    and 0.03 <= 1 - hl / hh[b] <= 0.12
                    and hl >= seg.min() + 0.5 * (rim - seg.min())
                    and hh[b + 1 : n + 1].max() <= hh[b] * 1.0001
                ):
                    hi_ = int(b + ll[b : n + 1].argmin())
                    add(
                        "cup",
                        n,
                        hh[b],
                        hl,
                        int(a),
                        lambda: (
                            (
                                (int(a), float(hh[a])),
                                (int(lowi), float(ll[lowi])),
                                (int(b), float(hh[b])),
                                (hi_, float(hl)),
                            ),
                        ),
                    )
                    break
    return out


@dataclass(frozen=True)
class Found:
    kind: str
    start: int  # first bar of the pattern
    signal: int  # the bar it was recognised on
    trigger: float  # buy above this
    stop: float  # sell below this
    state: str  # waiting | breakout | stopped | failed | expired | done
    fill: int | None  # the bar the buy-stop would have filled on, if it did
    lines: Lines  # the pattern's own shape as polylines of (bar index, price): cup curve, flag channel, triangle lines, ...


def _state(sig: Sig, high: NDArray[Any], low: NDArray[Any]) -> tuple[str, int | None]:
    n, trig, stop, *_ = sig
    last = len(high) - 1
    for d in range(n + 1, min(n + VALID, last) + 1):
        if high[d] >= trig:
            if low[d : last + 1].min() <= stop:
                return "stopped", d
            return ("breakout" if last - d <= 4 else "done"), d
        if low[d] < stop:
            return "failed", None
    return ("waiting", None) if n + VALID > last else ("expired", None)


def find(
    high: list[float], low: list[float], close: list[float], volume: list[float], first: int = FIRST
) -> list[Found]:
    """Every pattern recognised from bar `first` on, oldest first, each with what became of its buy-stop order. Needs 130+ bars, else nothing."""
    h, lo, c, v = (np.asarray(x, dtype=float) for x in (high, low, close, volume))
    if len(c) <= FIRST or not (
        np.isfinite(c).all()
        and np.isfinite(h).all()
        and np.isfinite(lo).all()
        and np.isfinite(v).all()
    ):
        return []
    out = []
    for kind, sigs in detect(c, h, lo, v, first=first).items():
        if kind not in BULL_KINDS:
            continue
        for sg in sigs:
            state, fill = _state(sg, h, lo)
            out.append(Found(kind, sg[3], sg[0], sg[1], sg[2], state, fill, sg[4]))
    mh, ml = (
        1 / lo,
        1 / h,
    )  # the mirror image: a fall becomes a rise, so a bullish shape found here is a bearish one on the real prices
    for kind, sigs in detect(1 / c, mh, ml, v, first=first).items():
        if kind not in MIRROR:
            continue
        for sg in sigs:
            state, fill = _state(sg, mh, ml)
            back = tuple(tuple((i, 1 / px) for i, px in ln) for ln in sg[4])
            out.append(Found(MIRROR[kind], sg[3], sg[0], 1 / sg[1], 1 / sg[2], state, fill, back))
    return sorted(out, key=lambda f: (f.signal, f.kind))


ACTIVE = ("waiting", "breakout")


def active(found: list[Found]) -> dict[str, Found]:
    """The newest still-live finding of each kind: its buy-stop is still resting, or it filled within the last 5 bars and the stop has not been hit."""
    best: dict[str, Found] = {}
    for f in found:
        if f.state in ACTIVE:
            best[f.kind] = f
    return best


def bearish(kind: str) -> bool:
    return kind in BEAR_KINDS


def describe(f: Found) -> tuple[str, str, str]:
    """(tone, chip text, tooltip) of a live finding."""
    name = LABEL[f.kind]
    if bearish(f.kind):
        risk = 100 * (f.stop - f.trigger) / f.trigger
        text = (
            f"{name}: broke down"
            if f.state == "breakout"
            else f"{name}: breaks below {f.trigger:,.2f}"
        )
        return (
            "bad",
            text,
            f"{name} (a bearish shape): a break below {f.trigger:,.2f} (the bottom of the range) would confirm it, invalidated above {f.stop:,.2f} (the high of the range), a range of {risk:.1f}%. "
            + (
                "It broke down within the last 5 sessions and the stop level is intact. "
                if f.state == "breakout"
                else "Valid for 10 sessions from the signal. "
            )
            + "The product is long-only: read it as a reason to avoid or exit, not a short signal. Past tests found no edge over the market after costs.",
        )
    risk = 100 * (f.trigger - f.stop) / f.trigger
    if f.state == "breakout":
        text, tone = f"{name}: broke out", "good"
    else:
        text, tone = f"{name}: buy above {f.trigger:,.2f}", "info"
    detail = (
        f"{name}: buy-stop above {f.trigger:,.2f} (the top of the range), stop below {f.stop:,.2f} (the low of the range), a risk of {risk:.1f}%. "
        + (
            "It broke out within the last 5 sessions and the stop is intact. "
            if f.state == "breakout"
            else "The order is good for 10 sessions from the signal. "
        )
        + "Past tests found no edge over the market after costs: a shape to look at, not a signal."
    )
    return tone, text, detail
