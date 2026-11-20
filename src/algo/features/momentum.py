# ruff: noqa: E501
"""Momentum features that skip the latest sessions. A separate module on purpose: a feature's hash covers its module's source, so adding a function to `price` would change every price feature's hash.

Callers: algo.features.registry (ret_252_21d) and tests/unit/features/test_momentum.py. Nothing similar exists: `price.ret(n)` always ends at today.
User's instruction: "go to day instead of month" (the frozen 12-1 momentum candidate, whose score skips the latest month, on the platform's daily cadence). Same rules as the price features: a window with a missing session gives no value."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date

from algo.features._shared import Result, SessionBar, latest, q, window


def ret_skip(n: int, skip: int) -> Callable[[Sequence[date], Mapping[date, SessionBar]], Result]:
    """close[t-skip] / close[t-n] - 1, from the n+1 closes ending at t (the latest `skip` sessions are used only to date the value, not in it)."""

    def f(sessions: Sequence[date], bars: Mapping[date, SessionBar]) -> Result:
        out: Result = {}
        for i, d in enumerate(sessions):
            w = window(sessions, i, n + 1, bars)
            if w is not None:
                out[d] = (q(w[-1 - skip].close / w[0].close - 1), latest(w))
        return out

    return f
