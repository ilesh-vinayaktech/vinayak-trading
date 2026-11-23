# ruff: noqa: E501
"""Rise tilt v1 (rule D, FROZEN 2026-11-22): a weekly basket of the stocks the rise-odds model ranks highest, kept while they stay near the top.

Why: the rise-odds scores (algo.market.rise_odds) rank stocks by their chance of beating the median stock over 5 sessions. As a 5-day-hold slot portfolio they did not beat the equal-weight basket reliably
(scripts/study_rise_odds_portfolio.py); weighting a broad basket and trading only the weight changes did better and more consistently (scripts/study_rise_odds_tilt.py, variant D). algo.market.rise_tilt has the
rule's evidence in full. Development data only, and NOT validated: the evidence from here is forward paper trading, with costs that depend on the order size (about Rs 20 lakh for the ~70 stocks it holds).

FROZEN (change any of these and it is a new strategy id, not an edit; tests/unit/strategies/test_rise_tilt.py pins them):
  * decision day: the first session of each ISO week among the days that have rise-odds scores (decided after the close, filled at the next open); on every other day the targets are kept
  * hold: the members of the account's universe ranked 95 or more, plus held stocks still ranked 80 or more; equal weight; nothing else (a held stock with no rank, or no longer a member, is sold)
  * no stop, no cap on the number of names, no cooldown
Every rule is STATELESS (the ranks come from the stored rise odds, the held names from the account), so a restart decides the same thing."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from typing import Any

from algo.market.rise_tilt import BUY_PCT, KEEP_PCT, Points, target_set
from algo.strategies.nifty200_momentum import DataNotReady, IntervalMembership
from algo.strategy.base import Requirements, Strategy, StrategyParams, Targets
from algo.strategy.context import Context

WEIGHT_STEP = Decimal("1e-9")
FROZEN: dict[str, Any] = {
    "id": "rise_tilt", "version": "1", "buy_pct": BUY_PCT, "keep_pct": KEEP_PCT,
    "cadence": "first session of each ISO week", "weighting": "equal", "frozen_on": "2026-11-22",
}  # fmt: skip


class RiseTiltParams(StrategyParams):
    """No settings: the rule is frozen."""


def decide(
    day: Any, membership: IntervalMembership, held: set[int], points: Points
) -> tuple[Targets | None, dict[str, Any]]:
    if not points.scored or points.day != day:
        raise DataNotReady(f"no rise odds scores for {day}")
    members = membership.on(day)
    if not members:
        raise DataNotReady(f"no members of the universe on {day}")
    if not points.decision:
        return None, {
            "day": str(day),
            "decision": False,
            "held": sorted(held),
            "reason": "not a decision day: the basket changes on the first session of each week",
        }
    ranked = {i: p for i, p in points.pct.items() if i in members}
    keep = target_set(ranked, held & members)
    exits = {
        i: "left_universe"
        if i not in members
        else "rank_below_80"
        if i in points.pct
        else "not_scored"
        for i in sorted(held - keep)
    }
    entries = sorted(keep - held)
    weight = (Decimal(1) / len(keep)).quantize(WEIGHT_STEP, ROUND_DOWN) if keep else Decimal(0)
    audit = {
        "day": str(day), "decision": True, "members": len(members), "scored": len(points.pct), "held": sorted(held),
        "exits": exits, "entries": entries, "entry_reason": f"entry: rise-odds rank {BUY_PCT:g} or more",
    }  # fmt: skip
    return {i: weight for i in sorted(keep)}, audit


class RiseTilt(Strategy):
    id, version, Params = "rise_tilt", "1", RiseTiltParams

    def __init__(
        self, params: RiseTiltParams, membership: IntervalMembership, points: Points
    ) -> None:
        super().__init__(params)
        self.membership, self.points = membership, points
        self.audit: list[dict[str, Any]] = []

    @classmethod
    def required_history(cls, params: dict[str, Any]) -> int:
        return 0  # the ranks are read from the store, not computed from bars

    def universe(self, ctx: Context) -> list[int]:
        return self.membership.ever()

    def requirements(self) -> Requirements:
        return Requirements(lookback_days=10, adjust="split")

    def on_schedule(self, ctx: Context) -> Targets | None:
        targets, row = decide(
            ctx.now().date(), self.membership, set(ctx.portfolio.positions), self.points
        )
        self.audit.append(row)
        return targets
