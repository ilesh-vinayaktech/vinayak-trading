# ruff: noqa: E501
"""Moving-average cross features. A separate module on purpose: a feature's hash covers its module's source, so adding a function to `price` or `momentum` would change every feature in them.

Callers: algo.features.registry (dist_sma_50_200d) and tests/unit/features/test_trend.py. Nothing similar exists: `price.dist_sma(n)` compares the CLOSE with one average; a rule can only compare a feature with a number, so "the 50-day average is above the 200-day average" (a golden cross)
needs a feature of its own. User's instruction: "yes, add" (the golden-cross strategy, whose JSON named dist_sma_50_200d). Same rules as the price features: a window with a missing session gives no value, nothing is filled."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal

from algo.features._shared import Result, SessionBar, latest, q, window


def sma_gap(fast: int, slow: int) -> Callable[[Sequence[date], Mapping[date, SessionBar]], Result]:
    """mean(close[t-fast+1 .. t]) / mean(close[t-slow+1 .. t]) - 1, from the `slow` closes ending at t. Above 0 the fast average is above the slow one (a golden cross is on); below 0 it is a death cross."""

    def f(sessions: Sequence[date], bars: Mapping[date, SessionBar]) -> Result:
        out: Result = {}
        for i, d in enumerate(sessions):
            w = window(sessions, i, slow, bars)
            if w is not None:
                fast_mean = sum((b.close for b in w[-fast:]), Decimal(0)) / fast
                slow_mean = sum((b.close for b in w), Decimal(0)) / slow
                out[d] = (q(fast_mean / slow_mean - 1), latest(w))
        return out

    return f
