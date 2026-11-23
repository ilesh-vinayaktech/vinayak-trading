# ruff: noqa: E501
"""A user's watchlist: the listed stocks they follow, newest first, each with the price it was added at. One place for the rules so the
console and the Telegram bot cannot disagree: symbols are matched upper-case, only listed equities can be added, a list holds at most
MAX_WATCHED stocks, adding twice changes nothing, and a list is the user's own."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg

MAX_WATCHED = 50


class WatchError(Exception):
    pass


class NoSuchStock(WatchError):
    pass


class WatchlistFull(WatchError):
    pass


def items(conn: psycopg.Connection, user_id: UUID) -> list[tuple[Any, ...]]:
    """(instrument id, symbol, name, added at, added price), newest first."""
    return conn.execute(
        "SELECT i.instrument_id, i.symbol, i.name, w.added_at, w.added_price FROM watchlist w JOIN instrument i USING (instrument_id)"
        " WHERE w.user_id=%s ORDER BY w.added_at DESC, i.symbol",
        (user_id,),
    ).fetchall()


def add(
    conn: psycopg.Connection, user_id: UUID, symbol: str, now: datetime
) -> tuple[str, Decimal | None, bool]:
    """(symbol, price it was added at, whether it was new). The price is the live one if the feed has quoted the stock, else the last daily close."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise NoSuchStock(f"no listed stock {sym}")
    held = conn.execute("SELECT count(*) FROM watchlist WHERE user_id=%s", (user_id,)).fetchone()
    if held and held[0] >= MAX_WATCHED:
        raise WatchlistFull(f"the watchlist holds at most {MAX_WATCHED} stocks")
    price = conn.execute(
        "SELECT coalesce((SELECT ltp FROM live_quote WHERE instrument_id=%s),"
        " (SELECT close FROM bar_1d WHERE instrument_id=%s AND source='nse' ORDER BY ts DESC, dataset_version DESC LIMIT 1))",
        (row[0], row[0]),
    ).fetchone()
    cur = conn.execute(
        "INSERT INTO watchlist (user_id, instrument_id, added_at, added_price) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (user_id, row[0], now, price[0] if price else None),
    )
    return sym, price[0] if price else None, cur.rowcount == 1


def remove(conn: psycopg.Connection, user_id: UUID, instrument_id: int) -> bool:
    return (
        conn.execute(
            "DELETE FROM watchlist WHERE user_id=%s AND instrument_id=%s", (user_id, instrument_id)
        ).rowcount
        == 1
    )


def remove_symbol(conn: psycopg.Connection, user_id: UUID, symbol: str) -> bool:
    return (
        conn.execute(
            "DELETE FROM watchlist WHERE user_id=%s AND instrument_id IN (SELECT instrument_id FROM instrument WHERE symbol=%s)",
            (user_id, symbol.strip().upper()),
        ).rowcount
        >= 1
    )
