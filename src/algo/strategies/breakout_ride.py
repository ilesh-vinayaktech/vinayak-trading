# ruff: noqa: E501
"""Breakout ride v1 (FROZEN 2026-11-21): buy any stock making a fresh 20-session closing high, hold until a strong sell signal, never churn.

Why this and not trend ride v2: the gate ablation (scripts/study_trend_ride_ablation.py, 16 on/off combinations, 10 and 20 slots) found the fresh breakout is the only component that consistently helps
(+0.65 Calmar at 10 slots, +0.29 at 20, better in 8 of 8 settings); the strong-stock tests (uptrend, within 10% of the 252-session high, top 20% by 126-session return) add little or nothing. The owner froze the breakout alone,
10 slots as the primary setting (20 allowed), as the paper-trading strategy (2026-11-21). Development evidence only: 2020-24, 10 slots +45.4% net CAGR / Calmar 1.30 vs the index +41.3% / 0.99; 20 slots +35.9% / 1.38. It has NOT been run on 2025-26
(trend ride v2 was, and missed its rule); the evidence from here is forward paper trading.

FROZEN (change any of these and it is a new strategy id, not an edit; tests/unit/strategies/test_breakout_ride.py pins them):
  * universe: point-in-time members on the decision day; READY = a bar today and 252 sessions of history; over 5% unready is an explicit DataNotReady
  * entry: READY, not held, not cooling, and today's close is above the highest close of the previous 20 sessions; strongest first (126-session return; ties: lower instrument id)
  * exit: left the universe, or a strong sell signal (`hold_strong`: 3 closes under EMA50, or the 4 ATR chandelier); a merely weak held name is kept; 20 sessions of cooldown after a sell signal
  * sizing: max_positions slots (10 or 20) of 1/max_positions each, equal weight, decided after the close, filled at the next open
  * costs assumed in the study: the platform's DB schedule plus slippage, about 0.40% a round trip at Rs 20,000 a trade
Every rule is STATELESS (computed from price history and the holdings), so a restart decides the same thing."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from typing import Any, Literal

from algo.strategies import hold_strong
from algo.strategies.nifty200_momentum import DataNotReady, IntervalMembership
from algo.strategy.base import Requirements, Strategy, StrategyParams, Targets
from algo.strategy.context import Context

BREAKOUT = 20  # sessions: the close must beat the highest close of this many previous sessions
COOLDOWN = hold_strong.COOLDOWN  # sessions a strong sell signal blocks buying the stock again
LOOKBACK_DAYS = (
    420  # calendar days: ~290 sessions, ample for the 252-session warm-up across holidays
)
MAX_UNREADY = Decimal("0.05")
WEIGHT_STEP = Decimal("1e-9")
NO_BAR_FIRST = Decimal(
    "-1e9"
)  # a held name with no bar today cannot be sold, so it is the last to be dropped for the limit
FROZEN: dict[str, Any] = {
    "id": "breakout_ride", "version": "1", "breakout": BREAKOUT, "cooldown": COOLDOWN, "warmup": hold_strong.WARMUP,
    "exit": {"confirm": hold_strong.CONFIRM, "ema": hold_strong.EMA_LEN, "stop_window": hold_strong.STOP_WINDOW, "atr_len": hold_strong.ATR_LEN, "atr_mult": hold_strong.ATR_MULT},
    "order": "126-session return, highest first", "slots": [10, 20], "frozen_on": "2026-11-21",
}  # fmt: skip


class BreakoutRideParams(StrategyParams):
    max_positions: Literal[10, 20] = (
        10  # the only setting; the breakout, the exit and the cooldown are frozen
    )


def decide(
    ctx: Context, membership: IntervalMembership, p: BreakoutRideParams
) -> tuple[Targets, dict[str, Any]]:
    day = ctx.now().date()
    members = sorted(membership.on(day))
    if not members:
        raise DataNotReady(f"no members of the universe on {day}")
    held = set(ctx.portfolio.positions)
    hist = ctx.data.history(members, LOOKBACK_DAYS)
    ready: dict[int, hold_strong.Strength] = {}
    new_high: set[int] = set()
    not_ready: list[int] = []
    for iid in members:
        bars = hist.get(iid, [])
        r = hold_strong.read(bars, COOLDOWN) if bars and bars[-1].ts.date() == day else None
        if r is None:
            not_ready.append(iid)
            continue
        ready[iid] = r
        if bars[-1].close > max(b.close for b in bars[-1 - BREAKOUT : -1]):
            new_high.add(iid)
    if Decimal(len(not_ready)) / Decimal(len(members)) > MAX_UNREADY:
        raise DataNotReady(f"{len(not_ready)} of {len(members)} members unready on {day}")

    keep: list[int] = []
    exits: dict[int, str] = {}
    for iid in sorted(held):
        if iid not in members:
            exits[iid] = "left_universe"
        elif iid in ready and ready[iid].sell:
            exits[iid] = "strong_sell"
        else:
            keep.append(iid)  # not sold: still holding, or no bar today (it cannot be traded)
    if (
        len(keep) > p.max_positions
    ):  # a position still being sold down can keep the count above the limit: keep the strongest, names with no bar first
        ranked = sorted(keep, key=lambda i: (-ready[i].ret if i in ready else NO_BAR_FIRST, i))
        dropped = set(ranked[p.max_positions :])
        exits.update({i: "over_limit" for i in dropped})
        keep = [i for i in keep if i not in dropped]
    candidates = sorted(
        (-ready[i].ret, i) for i in new_high if i not in held and not ready[i].cooling
    )
    entries = [iid for _, iid in candidates[: max(p.max_positions - len(keep), 0)]]
    weight = (Decimal(1) / p.max_positions).quantize(WEIGHT_STEP, ROUND_DOWN)
    audit = {
        "day": str(day), "members": len(members), "ready": len(ready), "not_ready": not_ready,
        "held": sorted(held), "exits": exits, "entries": entries,
    }  # fmt: skip
    return {iid: weight for iid in keep + entries}, audit


class BreakoutRide(Strategy):
    id, version, Params = "breakout_ride", "1", BreakoutRideParams

    def __init__(self, params: BreakoutRideParams, membership: IntervalMembership) -> None:
        super().__init__(params)
        self.p, self.membership = params, membership
        self.audit: list[dict[str, Any]] = []

    @classmethod
    def required_history(cls, params: dict[str, Any]) -> int:
        return hold_strong.WARMUP

    def universe(self, ctx: Context) -> list[int]:
        return self.membership.ever()

    def requirements(self) -> Requirements:
        return Requirements(lookback_days=LOOKBACK_DAYS, adjust="split")

    def on_schedule(self, ctx: Context) -> Targets | None:
        day = ctx.now().date()
        why = self.membership.unusable_reason(day)
        if ctx.mode == "strict" and why is not None:
            self.audit.append(
                {"day": str(day), "skipped": "strict: membership evidence unusable", "reasons": why}
            )
            return None
        targets, row = decide(ctx, self.membership, self.p)
        self.audit.append(row)
        return targets
