# ruff: noqa: E501
"""Trend ride v2 (long-only, daily): buy only STRONG stocks making a fresh high, hold until a STRONG sell signal, never churn.

v1 bought every fresh high inside an uptrend and sold on a 3 ATR stop or the EMA50: it traded about 15k times in 5 years and cost took most of the profit.
v2 (scripts/study_hold_strong.py): the rules live in `algo.strategies.hold_strong` (strong = in an uptrend, within 10% of the 252-session high, 126-session return in the
best 20% of the members; sell = 3 closes under EMA50 or the 4 ATR chandelier; 20 sessions of cooldown after a sell signal). UNVALIDATED beyond the dev-period study.

Every rule is STATELESS, computed from price history and the current holdings (a restart decides the same thing). Rules (fixed, versioned with `version`):
  * universe: point-in-time members on the decision day
  * READY: a bar today and WARMUP sessions of history; others are reported, never silently dropped
  * entry: READY, not held, firm, in the top 20% by 126-session return, a close above the highest close of the previous `breakout` sessions, not cooling;
    the strongest first (126-session return; ties: lower instrument id)
  * exit (held names): left the universe, or a strong sell signal. A held name that is merely weak is kept
  * a held name with no bar today is kept (it cannot be traded); sizing: max_positions slots of 1/max_positions each; over 5% of members unready is an explicit DataNotReady
Decided after each session's close, filled at the next open by the engine (or the paper runner)."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from typing import Any, Literal

from algo.strategies import hold_strong
from algo.strategies.nifty200_momentum import DataNotReady, IntervalMembership
from algo.strategy.base import Requirements, Strategy, StrategyParams, Targets
from algo.strategy.context import Context

LOOKBACK_DAYS = 420  # calendar days: ~290 sessions, ample for WARMUP (252) across holidays
MAX_UNREADY = Decimal("0.05")
WEIGHT_STEP = Decimal("1e-9")
NO_BAR_FIRST = Decimal(
    "-1e9"
)  # a held name with no bar today cannot be sold, so it is the last to be dropped for the limit


class TrendRideParams(StrategyParams):
    breakout: Literal[20, 55] = 20
    near_high: Literal[50, 60, 70, 80, 90] = (
        90  # percent of its 252-session high the close must be at or above
    )
    cooldown: Literal[0, 10, 20, 40] = (
        20  # sessions a strong sell signal blocks buying the stock again
    )
    max_positions: Literal[5, 10, 20] = 10


def decide(
    ctx: Context, membership: IntervalMembership, p: TrendRideParams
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
        r = (
            hold_strong.read(bars, p.cooldown, Decimal(p.near_high) / 100)
            if bars and bars[-1].ts.date() == day
            else None
        )
        if r is None:
            not_ready.append(iid)
            continue
        ready[iid] = r
        if bars[-1].close > max(b.close for b in bars[-1 - p.breakout : -1]):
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
            keep.append(iid)  # still strong enough, or no bar today (it cannot be traded)
    if (
        len(keep) > p.max_positions
    ):  # a position still being sold down can keep the count above the limit: keep the strongest, names with no bar first
        ranked = sorted(keep, key=lambda i: (-ready[i].ret if i in ready else NO_BAR_FIRST, i))
        dropped = set(ranked[p.max_positions :])
        exits.update({i: "over_limit" for i in dropped})
        keep = [i for i in keep if i not in dropped]
    best = hold_strong.top_rs({i: r.ret for i, r in ready.items()})
    candidates = sorted(
        (-ready[i].ret, i)
        for i in best & new_high
        if i not in held and ready[i].firm and not ready[i].cooling
    )
    entries = [iid for _, iid in candidates[: max(p.max_positions - len(keep), 0)]]
    weight = (Decimal(1) / p.max_positions).quantize(WEIGHT_STEP, ROUND_DOWN)
    audit = {
        "day": str(day),
        "members": len(members),
        "ready": len(ready),
        "not_ready": not_ready,
        "held": sorted(held),
        "exits": exits,
        "entries": entries,
    }
    return {iid: weight for iid in keep + entries}, audit


class TrendRide(Strategy):
    id, version, Params = "trend_ride", "2", TrendRideParams

    def __init__(self, params: TrendRideParams, membership: IntervalMembership) -> None:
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
