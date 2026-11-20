# ruff: noqa: E501
"""Trend pullback v2 (long-only, daily): buy a STRONG Nifty 200 stock on a dip, hold until a STRONG sell signal, never churn.

v1 sold as soon as RSI(5) recovered (about 6 sessions) and cost ate the profit; v2 follows scripts/study_hold_strong.py: the strength and sell rules live in
`algo.strategies.hold_strong` (strong = uptrend, within 10% of the 252-session high, 126-session return in the best 20% of the members; sell = 3 closes under EMA50
or the 4 ATR chandelier; 20 sessions of cooldown after a sell signal). UNVALIDATED beyond the dev-period study.

Pure decision logic like the momentum strategy: membership arrives as plain interval data and prices only through Context.
Every rule is STATELESS, computed from price history and the current holdings, so a restart (or the paper runner) decides
the same thing without having to remember entry prices. Rules (fixed, versioned with `version`):
  * universe: point-in-time members on the decision day
  * READY: a bar today and enough history for the trend average and the strength rules; others are reported, never silently dropped
  * entry: READY, not held, strong (see above), not cooling, close above SMA(trend_sma), RSI(5) below entry_rsi; the strongest first (126-session return; ties: lower instrument id)
  * exit (held names): left the universe, or a strong sell signal. A held name that is merely weak, or whose RSI recovered, is kept
  * a held name with no bar today is kept (it cannot be traded) and counted as unready
  * sizing: max_positions slots of 1/max_positions each; unfilled slots stay cash
  * over 5% of members unready on a decision day is an explicit DataNotReady, never a quiet skip
Decided after each session's close, filled at the next open by the engine (or by the paper runner)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_DOWN, Decimal
from typing import Any, Literal

from algo.data.reader import AdjBar
from algo.indicators import catalog, core
from algo.strategies import hold_strong
from algo.strategies.nifty200_momentum import DataNotReady, IntervalMembership
from algo.strategy.base import Requirements, Strategy, StrategyParams, Targets
from algo.strategy.context import Context

RSI_LEN = 5
LOOKBACK_DAYS = (
    420  # calendar days; comfortably holds the 200-day average plus warm-up across holidays
)
WARMUP = 10  # sessions beyond the trend average before RSI and SMA are both settled
MAX_UNREADY = Decimal("0.05")
WEIGHT_STEP = Decimal("1e-9")
NO_BAR_FIRST = Decimal(
    "-1e9"
)  # a held name with no bar today is the last to be dropped for the limit


class TrendPullbackParams(StrategyParams):
    trend_sma: Literal[100, 200] = 200
    entry_rsi: Literal[20, 25, 30] = 30
    near_high: Literal[50, 60, 70, 80, 90] = (
        90  # percent of its 252-session high the close must be at or above
    )
    cooldown: Literal[0, 10, 20, 40] = (
        20  # sessions a strong sell signal blocks buying the stock again
    )
    max_positions: Literal[5, 10, 20] = 10


_CACHE: dict[tuple[Any, ...], tuple[Decimal, Decimal, Decimal] | None] = {}
_CACHE_MAX = 3_000_000


def clear_indicator_cache() -> None:
    """Forget the memoised indicator values (a study run calls this first, so a changed adjustment is never served stale)."""
    _CACHE.clear()


def _indicators(bars: Sequence[AdjBar], trend: int) -> tuple[Decimal, Decimal, Decimal] | None:
    """(close, SMA(trend), RSI(RSI_LEN)) on the last bar, or None when the history is too short.

    A pure function of the bars it reads, so it is memoised on what identifies them (stock, first and last bar, length, their
    closes, trend): the trials of one study differ in thresholds, not in these values, and share them."""
    if len(bars) < trend + WARMUP:
        return None
    first, last = bars[0], bars[-1]
    key = (last.owner, first.ts, last.ts, len(bars), first.close, last.close, trend)
    if key in _CACHE:
        return _CACHE[key]
    series = catalog.Bars(
        [b.open for b in bars], [b.high for b in bars], [b.low for b in bars],
        [b.close for b in bars], [b.volume for b in bars],
    )  # fmt: skip
    sma = core.sma_last(series.close, trend)
    rsi = catalog.compute(f"rsi:{RSI_LEN}", series)[2]["value"][-1]
    out = None if sma is None or rsi is None else (last.close, sma, rsi)
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = out
    return out


def decide(
    ctx: Context, membership: IntervalMembership, p: TrendPullbackParams
) -> tuple[Targets, dict[str, Any]]:
    day = ctx.now().date()
    members = sorted(membership.on(day))
    if not members:
        raise DataNotReady(f"no members of the universe on {day}")
    held = set(ctx.portfolio.positions)
    hist = ctx.data.history(members, LOOKBACK_DAYS)
    ready: dict[int, tuple[Decimal, Decimal, Decimal]] = {}
    strength: dict[int, hold_strong.Strength] = {}
    not_ready: list[int] = []
    for iid in members:
        bars = hist.get(iid, [])
        today = bool(bars) and bars[-1].ts.date() == day
        values = _indicators(bars, p.trend_sma) if today else None
        strong = hold_strong.read(bars, p.cooldown, Decimal(p.near_high) / 100) if today else None
        if values is None or strong is None:
            not_ready.append(iid)
        else:
            ready[iid], strength[iid] = values, strong
    if Decimal(len(not_ready)) / Decimal(len(members)) > MAX_UNREADY:
        raise DataNotReady(f"{len(not_ready)} of {len(members)} members unready on {day}")

    keep: list[int] = []
    exits: dict[int, str] = {}
    for iid in sorted(held):
        if iid not in members:
            exits[iid] = "left_universe"
        elif iid in ready and strength[iid].sell:
            exits[iid] = "strong_sell"
        else:
            keep.append(iid)  # still strong enough, or no bar today (it cannot be traded)
    if len(keep) > p.max_positions:
        # A position still being sold down (orders are split by size or volume) is still held while its slot may already be
        # in use, so more than max_positions can be held. Keep the strongest; names with no bar today are kept first,
        # since they cannot be sold. Without this the targets add up to more than 100% and the run stops.
        ranked = sorted(keep, key=lambda i: (-strength[i].ret if i in ready else NO_BAR_FIRST, i))
        dropped = set(ranked[p.max_positions :])
        exits.update({i: "over_limit" for i in dropped})
        keep = [i for i in keep if i not in dropped]
    best = hold_strong.top_rs({i: s.ret for i, s in strength.items()})
    candidates = sorted(
        (-strength[i].ret, i)
        for i in best
        if i not in held and strength[i].firm and not strength[i].cooling
        and ready[i][0] > ready[i][1] and ready[i][2] < p.entry_rsi
    )  # fmt: skip
    entries = [iid for _, iid in candidates[: max(p.max_positions - len(keep), 0)]]
    weight = (Decimal(1) / p.max_positions).quantize(WEIGHT_STEP, ROUND_DOWN)
    audit = {
        "day": str(day), "members": len(members), "ready": len(ready), "not_ready": not_ready,
        "held": sorted(held), "exits": exits, "entries": entries,
    }  # fmt: skip
    return {iid: weight for iid in keep + entries}, audit


class TrendPullback(Strategy):
    id, version, Params = "trend_pullback", "2", TrendPullbackParams

    def __init__(self, params: TrendPullbackParams, membership: IntervalMembership) -> None:
        super().__init__(params)
        self.p = params
        self.membership = membership
        self.audit: list[dict[str, Any]] = []

    @classmethod
    def required_history(cls, params: dict[str, Any]) -> int:
        """Sessions of history a stock needs before this strategy can decide on it (the longest lookback plus warm-up)."""
        # a grid may leave a parameter out: the study then runs with its default
        trend = params.get("trend_sma", TrendPullbackParams.model_fields["trend_sma"].default)
        return max(int(trend) + WARMUP, hold_strong.WARMUP)

    def universe(self, ctx: Context) -> list[int]:
        return self.membership.ever()

    def requirements(self) -> Requirements:
        return Requirements(lookback_days=LOOKBACK_DAYS, adjust="split")

    def on_schedule(self, ctx: Context) -> Targets | None:
        day = ctx.now().date()
        why = self.membership.unusable_reason(day)
        if (
            ctx.mode == "strict" and why is not None
        ):  # incomplete / unpublished / unverified evidence
            self.audit.append(
                {"day": str(day), "skipped": "strict: membership evidence unusable", "reasons": why}
            )
            return None  # no decision: current positions are held
        targets, row = decide(ctx, self.membership, self.p)
        self.audit.append(row)
        return targets
