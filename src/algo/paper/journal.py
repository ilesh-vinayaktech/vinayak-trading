# ruff: noqa: E501
"""The decision journal (owner asked 2026-11-23 for more decision support): every FILLED paper order is paired first-in-first-out into closed trades, each with the reason
given when it was bought and when it was sold, the Rise-odds rank shown at the entry (where we had one), the days held and what it earned after costs. Pure: fills in, trades
out; money is Decimal. A buy's fee is split over its shares and a sell's fee over the shares it sells, so a trade carries only its own share of both. Shares still held are not
closed trades and do not appear."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class Fill:
    instrument_id: int
    symbol: str
    day: date
    side: str
    qty: Decimal
    price: Decimal
    fee: Decimal
    reason: str
    odds_pct: float | None = None  # Rise-odds rank (0-100) on the decision day, for a BUY


@dataclass(frozen=True)
class Trade:
    instrument_id: int
    symbol: str
    qty: Decimal
    entry_day: date
    exit_day: date
    entry_price: Decimal
    exit_price: Decimal
    entry_reason: str
    exit_reason: str
    entry_odds_pct: float | None
    pnl: Decimal  # after both fees
    return_pct: Decimal  # pnl over the cost of the shares
    days: int


def trades(fills: Sequence[Fill]) -> list[Trade]:
    """`fills` oldest first."""
    lots: dict[
        int, list[list[Any]]
    ] = {}  # instrument -> [[remaining qty, the buy fill, fee per share]]
    out: list[Trade] = []
    for x in fills:
        if x.side == "BUY":
            lots.setdefault(x.instrument_id, []).append([x.qty, x, x.fee / x.qty])
            continue
        sell_fee, left = x.fee / x.qty, x.qty
        book = lots.get(x.instrument_id, [])
        while left > 0 and book:
            lot = book[0]
            take = min(left, lot[0])
            buy: Fill = lot[1]
            pnl = take * (x.price - buy.price) - take * lot[2] - take * sell_fee
            out.append(
                Trade(
                    x.instrument_id,
                    x.symbol,
                    take,
                    buy.day,
                    x.day,
                    buy.price,
                    x.price,
                    buy.reason,
                    x.reason,
                    buy.odds_pct,
                    pnl,
                    100 * pnl / (take * buy.price),
                    (x.day - buy.day).days,
                )
            )
            lot[0] -= take
            left -= take
            if lot[0] == 0:
                book.pop(0)
    return out


def summary(done: Sequence[Trade]) -> dict[str, Any]:
    n = len(done)
    wins = sum(1 for t in done if t.pnl > 0)
    return {
        "trades": n,
        "wins": wins,
        "win_rate_pct": 100 * wins / n if n else None,
        "avg_return_pct": float(sum(t.return_pct for t in done) / n) if n else None,
        "avg_days": sum(t.days for t in done) / n if n else None,
        "net_pnl": sum((t.pnl for t in done), Decimal(0)),
    }
