# ruff: noqa: E501
"""The account marked at the latest prices: what each holding is worth, the cash and the equity. One place for the summary, the order screen and Telegram, so they cannot disagree.
A holding with no price yet is valued at its cost, never at zero."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import psycopg

from algo.ledger.ledger import Ledger
from algo.paper import book


@dataclass(frozen=True)
class Marked:
    equity: Decimal
    cash: Decimal
    values: dict[str, Decimal]  # symbol -> shares x last price
    ids: dict[str, int]  # symbol -> instrument id


def marks(
    conn: psycopg.Connection, ledger: Ledger, now: datetime
) -> tuple[dict[int, Decimal], dict[int, str]]:
    """(instrument id -> price to value it at, instrument id -> symbol) for what the ledger holds."""
    held = ledger.quantities()
    prices: dict[int, Decimal] = dict(
        conn.execute(
            "SELECT DISTINCT ON (instrument_id) instrument_id, close FROM bar_1d WHERE instrument_id = ANY(%s) AND ts <= %s ORDER BY instrument_id, ts DESC",
            (list(held), now),
        ).fetchall()
    )
    symbols: dict[int, str] = dict(
        conn.execute(
            "SELECT instrument_id, symbol FROM instrument WHERE instrument_id = ANY(%s)",
            (list(held),),
        ).fetchall()
    )
    return {iid: prices.get(iid, ledger.cost_basis(iid) / q) for iid, q in held.items()}, symbols


def marked(conn: psycopg.Connection, key: UUID, now: datetime) -> Marked:
    ledger = book.load(conn, key)
    prices, symbols = marks(conn, ledger, now)
    held = ledger.quantities()
    return Marked(
        equity=ledger.equity(prices),
        cash=ledger.cash,
        values={symbols[i]: q * prices[i] for i, q in held.items()},
        ids={symbols[i]: i for i in held},
    )
