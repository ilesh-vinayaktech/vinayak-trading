# ruff: noqa: E501
"""The impact of every order waiting for an answer, from the database: each order's stock profile and cost, the account as marked now, and the stock's NSE industry. `order_impact.impact` does the arithmetic."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg

from algo.data import sectors as sectors_data
from algo.live.market_calendar import IST
from algo.market import stock_profile
from algo.paper import order_impact, snapshot


def for_pending(conn: psycopg.Connection, key: UUID, now: datetime) -> dict[str, dict[str, Any]]:
    """order id -> impact, for the account's orders still waiting for an answer."""
    rows = conn.execute(
        "SELECT o.order_id, o.instrument_id, i.symbol, o.side, o.qty, o.ref_price FROM paper_order o JOIN instrument i USING (instrument_id)"
        " WHERE o.user_id=%s AND o.status='PENDING' AND o.expires_at > %s ORDER BY o.created_at",
        (key, now),
    ).fetchall()
    if not rows:
        return {}
    m = snapshot.marked(conn, key, now)
    industry = sectors_data.sectors_on(conn, now.astimezone(IST).date())
    industry_of = {sym: industry.get(iid) for sym, iid in m.ids.items()}
    return {
        str(oid): _one(
            conn, m, industry, industry_of, iid, symbol, side, Decimal(qty), Decimal(ref)
        )
        for oid, iid, symbol, side, qty, ref in rows
    }


def for_order(
    conn: psycopg.Connection,
    key: UUID,
    now: datetime,
    *,
    iid: int,
    side: str,
    qty: Decimal,
    price: Decimal,
) -> dict[str, Any]:
    """The same impact for an order not placed yet (the pre-trade ticket)."""
    row = conn.execute("SELECT symbol FROM instrument WHERE instrument_id=%s", (iid,)).fetchone()
    m = snapshot.marked(conn, key, now)
    industry = sectors_data.sectors_on(conn, now.astimezone(IST).date())
    industry_of = {sym: industry.get(i) for sym, i in m.ids.items()}
    return _one(conn, m, industry, industry_of, iid, row[0] if row else "", side, qty, price)


def _one(
    conn: psycopg.Connection,
    m: Any,
    industry: Any,
    industry_of: Any,
    iid: int,
    symbol: str,
    side: str,
    qty: Decimal,
    ref: Decimal,
) -> dict[str, Any]:
    loaded = stock_profile.load(conn, iid)
    profile = loaded.profile if loaded else None
    rt = (
        stock_profile.round_trip_pct(
            conn, day=loaded.day, price=ref, qty=qty, adv=Decimal(str(profile["adv_value"]))
        )
        if loaded and profile
        else None
    )
    return order_impact.impact(
        side=side, qty=qty, price=ref, profile=profile, round_trip_pct=rt,
        equity=m.equity, cash=m.cash, values=m.values, symbol=symbol, industry=industry.get(iid), industry_of=industry_of,
    )  # fmt: skip
