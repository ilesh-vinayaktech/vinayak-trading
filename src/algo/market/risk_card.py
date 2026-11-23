# ruff: noqa: E501
"""Risk card for one stock from its daily bars: how far it normally moves (ATR), how bad it has dipped, how liquid it is, and how many shares a fixed rupee risk buys
(owner asked 2026-11-23 for more decision support). No prediction: it shows size and cost, nothing about direction. Statistics are floats; the share count is Decimal
because it becomes an order. `profile` takes bars oldest first, every list the same length; `turnover` is the day's traded value in rupees."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from statistics import median

ATR_N = 14
STOP_ATRS = 2  # the stop sits this many ATRs from the entry
YEAR = 250
MIN_BARS = 30
ADV_DAYS = 20
MAX_SHARE_OF_ADV = Decimal("0.05")  # never size an order beyond 5% of a day's traded value


def profile(
    high: Sequence[float], low: Sequence[float], close: Sequence[float], turnover: Sequence[float]
) -> dict[str, float] | None:
    n = len(close)
    if n < MIN_BARS:
        return None
    tr = [
        max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
        for i in range(1, n)
    ]
    atr = sum(tr[-ATR_N:]) / ATR_N
    last = close[-1]
    yr = close[-YEAR:]
    peak, mdd = yr[0], 0.0
    for c in yr:
        peak = max(peak, c)
        mdd = min(mdd, c / peak - 1)
    moves = [close[i] / close[i - 1] - 1 for i in range(max(1, n - YEAR), n)]
    return {
        "price": last,
        "atr": atr,
        "atr_pct": 100 * atr / last,
        "stop_distance": STOP_ATRS * atr,
        "stop_price": last - STOP_ATRS * atr,
        "max_drawdown_pct": 100 * mdd,
        "worst_day_pct": 100 * min(moves),
        "adv_value": float(median(turnover[-ADV_DAYS:])),
    }


def size(
    risk: Decimal, price: Decimal, stop_distance: Decimal, *, adv_value: Decimal
) -> dict[str, object]:
    """Shares so that hitting the stop loses `risk` rupees, capped at 5% of a day's traded value."""
    if price <= 0 or stop_distance <= 0:
        return {"qty": 0, "value": Decimal(0), "limited_by": "none"}
    by_risk = int(risk / stop_distance)
    by_liq = int(adv_value * MAX_SHARE_OF_ADV / price)
    qty = min(by_risk, by_liq)
    return {
        "qty": qty,
        "value": qty * price,
        "limited_by": "liquidity" if by_liq < by_risk else "risk",
    }


def cost_vs_move(round_trip_pct: float, atr_pct: float) -> float:
    """Round-trip cost as a share of one typical day's move."""
    return round_trip_pct / atr_pct if atr_pct > 0 else float("inf")


def cost_words(share: float) -> str:
    if share < 0.1:
        return "cost is cheap next to a normal day's move"
    if share < 0.25:
        return "cost is noticeable: between a tenth and a quarter of a normal day's move"
    return "cost is heavy: a large part of a normal day's move is eaten before any gain"
