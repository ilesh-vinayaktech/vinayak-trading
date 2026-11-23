# ruff: noqa: E501
"""The book as one portfolio, from the database (owner asked 2026-11-23 for more decision support): the last year of daily returns of each holding and of the Nifty 500, the sector of each stock, and
`risk_view.analyse` over them. Used for the platform's own paper or live book and for the whole Kite account (shares bought by hand included). Statistics, so floats."""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg

from algo.data import sectors as sectors_data
from algo.portfolio import risk_view

RISK_DAYS = 260
SPLIT_JUMP = 0.4  # a one-day move beyond this in a close that is not split-adjusted is a corporate action, not a return: that day is left out for the stock


def _returns(rows: list[tuple[Any, ...]]) -> dict[Any, float]:
    out: dict[Any, float] = {}
    for (_, c0), (d1, c1) in zip(rows, rows[1:], strict=False):
        r = float(c1) / float(c0) - 1 if c0 else 0.0
        if abs(r) <= SPLIT_JUMP:
            out[d1] = r
    return out


def build(
    conn: psycopg.Connection,
    day: date,
    values: dict[str, float],
    ids: dict[str, int | None],
    cash: float,
) -> dict[str, Any]:
    """`values`: symbol -> marked value in rupees; `ids`: symbol -> instrument id (None where we do not know the stock); `cash` in rupees."""
    sec = sectors_data.sectors_on(conn, day)
    returns = {
        sym: _returns(
            conn.execute(
                "SELECT d, close FROM (SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date AS d, close, row_number() OVER (PARTITION BY ts ORDER BY dataset_version DESC) rn"
                " FROM bar_1d WHERE instrument_id=%s AND source='nse') x WHERE rn=1 ORDER BY d DESC LIMIT %s",
                (iid, RISK_DAYS),
            ).fetchall()[::-1]
        )
        for sym, iid in ids.items()
        if iid is not None
    }
    returns = {
        sym: r for sym, r in returns.items() if r
    }  # a stock with no bars has nothing to measure
    mkt = _returns(
        conn.execute(
            "SELECT trade_date, close FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 500' ORDER BY trade_date DESC LIMIT %s",
            (RISK_DAYS,),
        ).fetchall()[::-1]
    )
    sector_of = {sym: sec.get(iid) if iid is not None else None for sym, iid in ids.items()}
    return risk_view.analyse(values, cash, returns, mkt, sector_of)
