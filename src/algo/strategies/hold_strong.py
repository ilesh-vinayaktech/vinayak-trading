# ruff: noqa: E501
"""Buy only strong stocks, hold until a strong sell signal: the shared rules (scripts/study_hold_strong.py, 2026-11-20).

Why: the first versions of the trend strategies traded often and cost took most of the profit (5-23% of capital a year across the three at a 0.40-0.48% round trip);
holding about 44 sessions instead of 6-23 cut that to 2-5%. All rules are STATELESS (computed from the bars, no entry price is remembered). On one stock's bars:
  * firm   : UP (close over EMA50 and EMA50 at least 0.5% higher than 10 sessions ago) AND close within 10% of its 252-session high
  * ret    : the 126-session return; `top_rs` keeps the best 20% of the stocks being ranked (a stock must be firm AND in that top 20% to be bought)
  * sell   : close under EMA50 for 3 sessions in a row, OR close at or under the chandelier stop (22-session high minus 4 x ATR14). This is the only exit
  * cooling: `sell` was true on any of the last 20 sessions (today included): no re-entry, so a stock that just stopped out is not bought again at once
Decided after each session's close, filled at the next open by the engine (or the paper runner). UNVALIDATED beyond the dev-period study."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from algo.data.reader import AdjBar
from algo.indicators import core

WARMUP = 252  # sessions before the values are used: the 252-session high is the longest lookback
EMA_LEN, SLOPE_LAG, SLOPE_MIN = 50, 10, Decimal("0.005")
HIGH_LEN, NEAR_HIGH = 252, Decimal("0.90")
RS_LEN, RS_TOP = 126, Decimal("0.80")
CONFIRM, STOP_WINDOW, ATR_LEN, ATR_MULT = 3, 22, 14, 4
COOLDOWN = 20


@dataclass(frozen=True)
class Strength:
    ret: Decimal  # return over the last RS_LEN sessions
    firm: bool  # in an uptrend and near its 252-session high
    sell: bool  # strong sell signal today
    cooling: bool  # a strong sell signal inside the last COOLDOWN sessions


def read(
    bars: Sequence[AdjBar], cooldown: int = COOLDOWN, near_high: Decimal = NEAR_HIGH
) -> Strength | None:
    """The strength reading on the last bar, or None with fewer than WARMUP sessions. `cooldown` is the number of sessions a sell signal blocks re-entry (0: only today's sell counts); `near_high` is the share of its 252-session high the close must be at or above to count as firm."""
    if len(bars) < WARMUP:
        return None
    close = [b.close for b in bars]
    ema = core.ema(close, EMA_LEN)
    atr = core.rma(core.true_range([b.high for b in bars], [b.low for b in bars], close), ATR_LEN)
    top = core.highest([b.high for b in bars], STOP_WINDOW)
    n = len(close)

    def sell(i: int) -> bool:  # WARMUP sessions settle every value read here
        under = all(close[j] < ema[j] for j in range(i - CONFIRM + 1, i + 1))  # type: ignore[operator]
        return under or close[i] <= top[i] - ATR_MULT * atr[i]  # type: ignore[operator]

    up = close[-1] > ema[-1] and ema[-1] > ema[-1 - SLOPE_LAG] * (1 + SLOPE_MIN)  # type: ignore[operator]
    near = close[-1] >= near_high * max(close[-HIGH_LEN:])
    return Strength(
        close[-1] / close[-1 - RS_LEN] - 1,
        up and near,
        sell(n - 1),
        any(sell(i) for i in range(n - max(cooldown, 1), n)),
    )


def top_rs(rets: dict[int, Decimal]) -> set[int]:
    """The stocks whose return ranks in the top 20% of `rets` (percentile rank, ties share the average rank)."""
    vals = list(rets.values())
    n = len(vals)

    def pct(r: Decimal) -> Decimal:
        less, same = sum(v < r for v in vals), sum(v == r for v in vals)
        return (Decimal(less) + Decimal(same + 1) / 2) / n

    return {i for i, r in rets.items() if pct(r) >= RS_TOP}
