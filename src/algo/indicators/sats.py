"""SATS (Self-Aware Trend System) v1.17.3 by WillyAlgoTrader: its trend line and flips at the
script's default inputs (ported from its Pine source).

A Supertrend on the close whose band width follows a trend-quality index (efficiency, volatility
against its own baseline, position in the range, momentum), tighter on the trailing side, with a
slightly relaxable ratchet and an early "character flip" when the counter-trend move is the better
one. Not included: the score, grades, stop and targets, and the dashboard.

Backtest (2026-11-25, scripts/study_sats.py): no edge over a plain Supertrend or the market. It is
here to look at, not as a proven signal.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from algo.indicators import core
from algo.indicators.core import ONE, ZERO, Series

BASELINE, STRUCT, MOMENTUM, CHAR_AGE = 100, 20, 10, 5
HALF = Decimal("0.5")


def _d(x: str) -> Decimal:
    return Decimal(x)


def _clamp(v: Decimal) -> Decimal:
    return min(max(v, ZERO), ONE)


def _ramp(v: Decimal, lo: str, hi: str) -> Decimal:
    return _clamp((v - _d(lo)) / (_d(hi) - _d(lo)))


def sats(
    high: Sequence[Decimal],
    low: Sequence[Decimal],
    close: Sequence[Decimal],
    atr_length: int,
    width: Decimal,
    er_length: int,
) -> dict[str, Series]:
    """`up` / `down`: the trailing band while the trend is up / down. `buy` / `sell`: the band value
    on a bar where the trend flips, only after the script's warm-up. A bar uses no later bar."""
    size = len(close)
    out: dict[str, Series] = {k: [None] * size for k in ("up", "down", "buy", "sell")}
    atr = core.rma(core.true_range(high, low, close), atr_length)
    base = core.sma(atr, BASELINE)
    warm = max(50, atr_length + BASELINE - 2, er_length, STRUCT)
    trend: list[int] = []
    lower = upper = lcore = ucore = lanchor = uanchor = None
    am: Decimal | None = None  # smoothed multipliers: trailing side, opposite side
    pm: Decimal | None = None
    start = 0
    for t in range(size):
        c = close[t]
        prev = trend[t - 1] if t else 1
        # trend quality, 0..1
        er = ZERO
        net = ZERO
        if t >= er_length:
            net = c - close[t - er_length]
            path = sum(
                (abs(close[i] - close[i - 1]) for i in range(t - er_length + 1, t + 1)), ZERO
            )
            er = _clamp(abs(net) / path) if path else ZERO
        pos = HALF
        if t >= STRUCT - 1:
            hi, lo = max(high[t - STRUCT + 1 : t + 1]), min(low[t - STRUCT + 1 : t + 1])
            if hi != lo:
                pos = (c - lo) / (hi - lo)
        up_share = down_share = ZERO
        if t >= MOMENTUM - 1:
            bars = range(max(1, t - MOMENTUM + 1), t + 1)
            up_share = Decimal(sum(close[i] > close[i - 1] for i in bars)) / MOMENTUM
            down_share = Decimal(sum(close[i] < close[i - 1] for i in bars)) / MOMENTUM
        window = c - close[t - MOMENTUM] if t >= MOMENTUM else ZERO
        momentum = up_share if window > 0 else down_share if window < 0 else ZERO
        a, b = atr[t], base[t]
        ratio = a / b if a is not None and b else ONE
        vol = _ramp(ratio, "0.5", "1") if ratio < 1 else ONE - _ramp(ratio, "1.3", "2.2")
        struct = _clamp(abs(pos - HALF) * 2)
        tqi = _clamp(er * _d("0.35") + vol * _d("0.2") + struct * _d("0.25") + momentum * _d("0.2"))
        # band multipliers: wider when quality is poor, tighter on the trailing side
        poor = ONE - tqi
        sym = width * (_d("0.6") + _d("0.4") * (_d("0.6") + _d("0.8") * poor * poor.sqrt()))
        tight, loose = sym * (ONE - _d("0.15") * tqi), sym * (ONE + _d("0.2") * tqi)
        am = tight if am is None else am * _d("0.85") + tight * _d("0.15")
        pm = loose if pm is None else pm * _d("0.85") + loose * _d("0.15")
        flip_up = prev == -1 and upper is not None and c > upper
        flip_down = prev == 1 and lower is not None and c < lower
        # character flip: the counter-trend move is clearly the better one
        if t >= CHAR_AGE and t - start >= CHAR_AGE:
            up_part = _clamp(pos) * _d("0.25") + up_share * _d("0.2")
            down_part = _clamp(ONE - pos) * _d("0.25") + down_share * _d("0.2")
            up_q = _clamp(((er if net > 0 else ZERO) * _d("0.35") + up_part) / _d("0.8"))
            down_q = _clamp(((er if net < 0 else ZERO) * _d("0.35") + down_part) / _d("0.8"))
            side, other = (up_q, down_q) if prev == 1 else (down_q, up_q)
            if other > _d("0.55") and side < _d("0.25"):
                flip_down = flip_down or (prev == 1 and c < close[t - CHAR_AGE])
                flip_up = flip_up or (prev == -1 and c > close[t - CHAR_AGE])
        now = 1 if flip_up else -1 if flip_down else prev
        if a is not None:
            assert am is not None and pm is not None
            lwidth = (am if prev == 1 else pm) * a
            uwidth = (pm if prev == 1 else am) * a
            lraw, uraw = c - lwidth, c + uwidth
            llive = t >= 2 and trend[t - 1] == trend[t - 2] == 1
            ulive = t >= 2 and trend[t - 1] == trend[t - 2] == -1
            # the one-way ratchet ("core") holds until price breaks it or the raw band passes it
            lhold = (
                lcore is not None and lower is not None and close[t - 1] > lower and lraw <= lcore
            )
            uhold = (
                ucore is not None and upper is not None and close[t - 1] < upper and uraw >= ucore
            )
            lcore = lcore if lhold and lcore is not None else lraw
            ucore = ucore if uhold and ucore is not None else uraw
            lanchor = lanchor if lhold and llive and lanchor is not None else lwidth
            uanchor = uanchor if uhold and ulive and uanchor is not None else uwidth
            # the live band may sit behind the ratchet by half the width growth since it last moved
            lrelax = HALF * max(ZERO, lwidth - lanchor) if llive else ZERO
            urelax = HALF * max(ZERO, uwidth - uanchor) if ulive else ZERO
            lower, upper = max(lraw, lcore - lrelax), min(uraw, ucore + urelax)
            line = lower if now == 1 else upper
            out["up" if now == 1 else "down"][t] = line
            if now != prev and t >= warm:
                out["buy" if now == 1 else "sell"][t] = line
        if now != prev:
            start = t
        trend.append(now)
    return out
