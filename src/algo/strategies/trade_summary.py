# ruff: noqa: E501
"""What one chart trade would have made: each BUY paired with the SELL that closes it, for a fixed number of shares (100), with entry, exit, costs and profit.

Pure: it takes the replay rows (decisions with their next-open fills) and a `cost` function that says the statutory and broker charges of one order (or None when the schedule is unknown).
Costs are the broker's charges on each side plus a flat 5 bps slippage per side (100 shares are far below any bar's volume, so no participation term). A trade still open at the end of the rows is marked at the last close, as if sold there (its exit costs are then an estimate).
The same summary is attached to the BUY and to the SELL of a trade. A BUY on the very last bar has no fill yet and gets a pending summary. UNVALIDATED research, not advice."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

QTY = 100
SLIPPAGE_BPS = Decimal(5)
PAISA = Decimal("0.01")
Cost = Callable[[date, str, Decimal, Decimal], Decimal | None]


class Row(Protocol):
    day: date
    close: Decimal
    action: str | None
    fill_day: date | None
    fill_price: Decimal | None


def _money(x: Decimal) -> str:
    return format(x.quantize(PAISA, rounding=ROUND_HALF_UP), "f")


def _trade(buy: Row, sell: Row | None, last: Row, cost: Cost, qty: int) -> dict[str, Any]:
    base: dict[str, Any] = {"qty": qty, "status": "closed", "entry_day": None, "entry_price": None, "exit_day": None, "exit_price": None, "mark_day": None,
                            "gross": None, "charges": None, "slippage": None, "cost": None, "net": None, "return_pct": None}  # fmt: skip
    if buy.fill_price is None or buy.fill_day is None:
        return {
            **base,
            "status": "pending_entry",
        }  # decided on the last bar: it fills at the next open
    entry = buy.fill_price
    if sell is not None and sell.fill_price is not None and sell.fill_day is not None:
        exit_, exit_day, status = sell.fill_price, sell.fill_day, "closed"
    else:  # still held (or sold on the last bar, filling at the next open): marked at the last close
        exit_, exit_day, status = last.close, last.day, "open" if sell is None else "pending_exit"
    q = Decimal(qty)
    gross = (exit_ - entry) * q
    c_in, c_out = cost(buy.fill_day, "BUY", q, entry), cost(exit_day, "SELL", q, exit_)
    slip = (entry + exit_) * q * SLIPPAGE_BPS / Decimal(10_000)
    out = {**base, "status": status, "entry_day": buy.fill_day.isoformat(), "entry_price": _money(entry), "exit_day": exit_day.isoformat() if status == "closed" else None,
           "exit_price": _money(exit_), "mark_day": exit_day.isoformat() if status != "closed" else None, "gross": _money(gross), "slippage": _money(slip)}  # fmt: skip
    if c_in is not None and c_out is not None:
        total = c_in + c_out + slip
        out.update(
            charges=_money(c_in + c_out),
            cost=_money(total),
            net=_money(gross - total),
            return_pct=_money((gross - total) / (entry * q) * 100),
        )
    return out


def summarize(rows: Sequence[Row], cost: Cost, qty: int = QTY) -> list[dict[str, Any] | None]:
    """One entry per row: the trade summary for a BUY or the SELL that closes a trade, else None."""
    out: list[dict[str, Any] | None] = [None] * len(rows)
    open_at: int | None = None
    for i, r in enumerate(rows):
        if r.action == "BUY":
            open_at = i
        elif r.action == "SELL" and open_at is not None:
            out[open_at] = out[i] = _trade(rows[open_at], r, rows[-1], cost, qty)
            open_at = None
    if open_at is not None:
        out[open_at] = _trade(rows[open_at], None, rows[-1], cost, qty)
    return out
