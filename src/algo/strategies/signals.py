# ruff: noqa: E501
"""One stock's buy/hold/sell decisions for the trend-pullback strategy over a date range (decisions only, no P&L).

Uses the strategy's own indicator rule (close, SMA, RSI), the shared strength rules of `algo.strategies.hold_strong` and the stateless entry/exit tests,
applied to a single stock's adjusted daily bars, walking day by day with a held / not-held flag. A day with no action while `holding_after` is true is a HOLD. `holding` says whether the replay starts already holding the stock.
What this deliberately leaves out, because it concerns the whole portfolio and not one stock: the limit on how many stocks are
held at once, the choice among several stocks that are oversold on the same day (this chart cannot apply the "best 20% by 126-session return" test, which needs the other stocks), and index membership. So a BUY here is the
strategy's signal for this stock, not a promise that the full strategy would have bought it. A decision is made after the day's
close and filled at the next session's open (the fill is None on the last bar: there is no next session yet).
UNVALIDATED research: it shows how the rules read a chart, not that they make money."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from algo.data.reader import IST, AdjBar
from algo.indicators import catalog, core
from algo.strategies import hold_strong
from algo.strategies.breakout_ride import BREAKOUT, COOLDOWN  # noqa: E402
from algo.strategies.trend_pullback import RSI_LEN, WARMUP, TrendPullbackParams
from algo.strategies.trend_ride import TrendRideParams

STRENGTH_BARS = 300  # sessions of history handed to the strength rules (they need 252)


@dataclass(frozen=True)
class SignalDay:
    day: date
    close: Decimal
    sma: Decimal | None
    rsi: Decimal | None
    ready: bool  # enough history for the indicators and the strength rules
    action: str | None  # "BUY" or "SELL", decided after this day's close
    reason: str | None
    holding_after: bool
    fill_day: date | None
    fill_price: Decimal | None


def replay(
    bars: Sequence[AdjBar], p: TrendPullbackParams, start: date, end: date, *, holding: bool = False
) -> list[SignalDay]:
    """The decision on each session from `start` to `end` inclusive. Bars before `start` are history for the indicators."""
    series = catalog.Bars(
        [b.open for b in bars], [b.high for b in bars], [b.low for b in bars],
        [b.close for b in bars], [b.volume for b in bars],
    )  # fmt: skip
    sma = core.sma(series.close, p.trend_sma)
    rsi = catalog.compute(f"rsi:{RSI_LEN}", series)[2]["value"]
    held, out = holding, []
    for i, b in enumerate(bars):
        day = b.ts.astimezone(IST).date()
        if day > end:
            break
        if day < start:
            continue  # earlier days are only history for the indicators; the holding state begins at `start`
        strong = hold_strong.read(
            bars[max(0, i + 1 - STRENGTH_BARS) : i + 1], p.cooldown, Decimal(p.near_high) / 100
        )
        enough = (
            i + 1 >= p.trend_sma + WARMUP
            and sma[i] is not None
            and rsi[i] is not None
            and strong is not None
        )
        s, r = (sma[i], rsi[i]) if enough else (None, None)
        action = reason = None
        if (
            s is not None and r is not None and strong is not None
        ):  # (strong is None only when s is None)
            if held:
                if strong.sell:
                    action, reason = "SELL", "strong_sell"
            elif b.close > s and r < p.entry_rsi and strong.firm and not strong.cooling:
                action, reason = "BUY", "oversold in an uptrend"
            held = held if action is None else action == "BUY"
        nxt = bars[i + 1] if action and i + 1 < len(bars) else None
        out.append(
            SignalDay(
                day, b.close, s, r, s is not None, action, reason, held,
                nxt.ts.astimezone(IST).date() if nxt else None, nxt.open if nxt else None,
            )
        )  # fmt: skip
    return out


def ride_replay(
    bars: Sequence[AdjBar], p: TrendRideParams, start: date, end: date, *, holding: bool = False
) -> list[SignalDay]:
    """The same walk for trend_ride v2: BUY a firm stock (not cooling) on a fresh `breakout`-session high, SELL on a strong sell signal; no RSI or SMA to show."""
    held, out = holding, []
    for i, b in enumerate(bars):
        day = b.ts.astimezone(IST).date()
        if day > end:
            break
        if day < start:
            continue
        strong = hold_strong.read(
            bars[max(0, i + 1 - STRENGTH_BARS) : i + 1], p.cooldown, Decimal(p.near_high) / 100
        )
        action = reason = None
        if strong is not None:
            if held:
                if strong.sell:
                    action, reason = "SELL", "strong_sell"
            elif (
                strong.firm
                and not strong.cooling
                and b.close > max(x.close for x in bars[max(0, i - p.breakout) : i])
            ):
                action, reason = "BUY", "fresh high in a strong uptrend"
            held = held if action is None else action == "BUY"
        nxt = bars[i + 1] if action and i + 1 < len(bars) else None
        out.append(
            SignalDay(
                day, b.close, None, None, strong is not None, action, reason, held,
                nxt.ts.astimezone(IST).date() if nxt else None, nxt.open if nxt else None,
            )
        )  # fmt: skip
    return out


def breakout_replay(
    bars: Sequence[AdjBar], start: date, end: date, *, holding: bool = False
) -> list[SignalDay]:
    """The same walk for breakout_ride v1 (frozen): BUY any stock (not cooling) on a fresh 20-session closing high, SELL on a strong sell signal. One stock's signal, not the slot limit or the order among stocks."""
    held, out = holding, []
    for i, b in enumerate(bars):
        day = b.ts.astimezone(IST).date()
        if day > end:
            break
        if day < start:
            continue
        strong = hold_strong.read(bars[max(0, i + 1 - STRENGTH_BARS) : i + 1], COOLDOWN)
        action = reason = None
        if strong is not None:
            if held:
                if strong.sell:
                    action, reason = "SELL", "strong_sell"
            elif not strong.cooling and b.close > max(
                x.close for x in bars[max(0, i - BREAKOUT) : i]
            ):
                action, reason = (
                    "BUY",
                    f"close above the highest close of the previous {BREAKOUT} sessions",
                )
            held = held if action is None else action == "BUY"
        nxt = bars[i + 1] if action and i + 1 < len(bars) else None
        out.append(
            SignalDay(
                day, b.close, None, None, strong is not None, action, reason, held,
                nxt.ts.astimezone(IST).date() if nxt else None, nxt.open if nxt else None,
            )
        )  # fmt: skip
    return out
