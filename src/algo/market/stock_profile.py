# ruff: noqa: E501
"""One stock's risk profile and the cost of trading it, from the database (the risk card and the order screen share this). The profile is `risk_card.profile` over the NSE daily bars since the stock's latest
split or bonus (earlier prices are on another scale), at most 300 sessions. A cost schedule that does not cover the day gives no cost (None), never a made-up one."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import psycopg

from algo.backtest.costs.policy import Liquidity
from algo.backtest.costs.schedule import NoScheduleForDate
from algo.market import risk_card
from algo.paper.jobs import cost_policy

MAX_BARS = 300


@dataclass(frozen=True)
class Loaded:
    profile: dict[str, float] | None  # None: too few bars since the split to say
    day: date  # the last bar
    bars: int


def load(conn: psycopg.Connection, instrument_id: int) -> Loaded | None:
    """None when the stock has no daily bars at all."""
    split = conn.execute(
        "SELECT max(ex_date) FROM corporate_action WHERE instrument_id=%s AND kind IN ('split','bonus') AND status='ok' AND ex_date <= current_date",
        (instrument_id,),
    ).fetchone()
    cut = split[0] if split else None
    rows = conn.execute(
        "SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date, high::float8, low::float8, close::float8, volume::float8 FROM ("
        " SELECT DISTINCT ON (ts) * FROM bar_1d WHERE instrument_id=%s AND source='nse' ORDER BY ts, dataset_version DESC) x"
        " WHERE (ts AT TIME ZONE 'Asia/Kolkata')::date >= coalesce(%s::date, '1900-01-01') ORDER BY ts DESC LIMIT %s",
        (instrument_id, cut, MAX_BARS),
    ).fetchall()[::-1]
    if not rows:
        return None
    prof = risk_card.profile(
        [r[1] for r in rows],
        [r[2] for r in rows],
        [r[3] for r in rows],
        [r[3] * r[4] for r in rows],
    )
    return Loaded(prof, rows[-1][0], len(rows))


def round_trip_pct(
    conn: psycopg.Connection, *, day: date, price: Decimal, qty: Decimal, adv: Decimal
) -> float | None:
    """Buying and selling `qty` shares at `price` costs this many percent of the trade: the schedule's statutory and broker charges both ways plus slippage on each side at a day's average volume."""
    if qty <= 0 or price <= 0:
        return None
    try:
        pol = cost_policy(conn)
        charges = (
            pol.charges(day, "BUY", qty, price).total + pol.charges(day, "SELL", qty, price).total
        )
        _, bps = pol.fill(
            "BUY",
            price,
            qty,
            Liquidity(volume=max(adv / price, Decimal(1)), range_bps=Decimal(0), adv_value=adv),
        )
    except NoScheduleForDate:
        return None
    return float(100 * charges / (qty * price) + 2 * bps / 100)
