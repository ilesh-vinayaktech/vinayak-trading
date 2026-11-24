# ruff: noqa: E501
"""The forward scoreboard of one paper or live account: what it has earned since it started against the market over the SAME days, and whether that is enough evidence to say anything.
Pure: the equity curve, the benchmark closes and the closed-trade counts in, plain numbers out. Gross benchmark (a total-return index before costs) against a net account flatters the market,
so a small lead is not a lead. Until MIN_DAYS sessions and MIN_TRADES closed trades the verdict is `too_early` whatever the numbers say (owner's frozen-strategy rule: forward evidence only; a
10-stock 5-year test only sees large edges, so a few weeks cannot)."""

from __future__ import annotations

import random
import statistics
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

MIN_DAYS = 60
MIN_TRADES = 30


def _on_or_before(closes: Sequence[tuple[date, Decimal]], day: date) -> Decimal | None:
    best = None
    for d, v in closes:
        if d <= day:
            best = v
    return best


def build(
    *,
    initial_cash: Decimal,
    started_on: date,
    curve: Sequence[tuple[date, Decimal]],
    bench: Sequence[tuple[date, Decimal]],
    trades: int,
    wins: int,
) -> dict[str, Any]:
    """`curve` and `bench` are (day, value) oldest first."""
    days = len(curve)
    out: dict[str, Any] = {
        "days": days,
        "trades": trades,
        "win_rate_pct": 100 * wins / trades if trades else None,
        "return_pct": None,
        "benchmark_pct": None,
        "excess_pct": None,
    }
    if curve:
        last_day, last = curve[-1]
        out["return_pct"] = float(100 * (last / initial_cash - 1))
        base, end = _on_or_before(bench, started_on), _on_or_before(bench, last_day)
        if base and end:
            out["benchmark_pct"] = float(100 * (end / base - 1))
            out["excess_pct"] = out["return_pct"] - out["benchmark_pct"]
    if days < MIN_DAYS or trades < MIN_TRADES or out["excess_pct"] is None:
        out["verdict"] = "too_early"
        out["note"] = (
            f"{days} of {MIN_DAYS} sessions and {trades} of {MIN_TRADES} closed trades so far: too little to say if it beats the market."
        )
    else:
        out["verdict"] = "ahead" if out["excess_pct"] > 0 else "behind"
        out["note"] = (
            "Enough days and trades to read, but a lead over a gross index is a screen, not proof."
        )
    return out


BASKET = 10  # stocks per random basket: the slots the frozen strategies use
DRAWS = 1000
MIN_POOL = 30  # fewer liquid stocks than this and a random basket says nothing


def random_baskets(
    returns: Sequence[float], account_pct: float, *, n: int = BASKET, draws: int = DRAWS
) -> dict[str, float] | None:
    """The luck yardstick: `draws` equal-weight buy-and-hold baskets of `n` stocks picked at random from `returns` (percent over the account's own days, zero cost), the middle 80% of their results,
    and the share of them the account beat. Fixed seed, so the same data always gives the same answer. None when the pool is too small."""
    if len(returns) < max(MIN_POOL, n):
        return None
    rng = random.Random(0)
    res = sorted(statistics.fmean(rng.sample(returns, n)) for _ in range(draws))
    return {
        "median_pct": res[draws // 2],
        "p10_pct": res[draws // 10],
        "p90_pct": res[draws * 9 // 10],
        "beat_pct": 100 * sum(1 for r in res if account_pct > r) / draws,
    }
