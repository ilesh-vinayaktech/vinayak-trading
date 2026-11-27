# ruff: noqa: E501
"""Global closes for the morning forecast: US index closes and the US VIX from Yahoo Finance's chart endpoint (unofficial, no key: it can change without notice, so a payload
that does not parse is an error, never a guess), and GIFT Nifty at 08:45 IST from Kite minute candles. Stored in `global_daily`."""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg

IST = ZoneInfo("Asia/Kolkata")
YAHOO = {"SP500": "^GSPC", "NASDAQ": "^IXIC", "VIXUS": "^VIX"}
GIFT = "GIFT0845"
GIFT_AT = time(
    8, 45
)  # the morning reading: GIFT Nifty trades long before the Indian open, this is what a trader sees at breakfast


def _easter(year: int) -> date:
    """Easter Sunday (the anonymous Gregorian algorithm)."""
    a, (b, c) = year % 19, divmod(year, 100)
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    wd = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    month, day = divmod(h + wd - 7 * ((a + 11 * h + 22 * wd) // 451) + 114, 31)
    return date(year, month, day + 1)


def us_holiday(d: date) -> bool:
    """A regular NYSE full-day closure on a weekday. One-off closures (national mourning, storms) are not known here."""
    y = d.year

    def nth(month: int, weekday: int, n: int) -> date:
        first = date(y, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))

    def observed(month: int, day: int) -> date:  # Saturday -> Friday, Sunday -> Monday
        x = date(y, month, day)
        return x + timedelta(days={5: -1, 6: 1}.get(x.weekday(), 0))

    new_year = date(y, 1, 1)  # on a Saturday it is not moved to the Friday
    return d in {
        new_year + timedelta(days=new_year.weekday() == 6),
        nth(1, 0, 3),  # Martin Luther King Day
        nth(2, 0, 3),  # Washington's Birthday
        _easter(y) - timedelta(days=2),  # Good Friday
        nth(6, 0, 1) - timedelta(days=7),  # Memorial Day: last Monday of May
        observed(6, 19),  # Juneteenth (NYSE since 2022)
        observed(7, 4),
        nth(9, 0, 1),  # Labor Day
        nth(11, 3, 4),  # Thanksgiving
        observed(12, 25),
    } and (y >= 2022 or d != observed(6, 19))


def yahoo_url(symbol: str, start: date, end: date) -> str:
    p1 = int(datetime.combine(start, time(0), UTC).timestamp())
    p2 = int(datetime.combine(end, time(23, 59), UTC).timestamp())
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?period1={p1}&period2={p2}&interval=1d"


def parse_yahoo(raw: bytes) -> list[tuple[date, float]]:
    """(date, close) per session, oldest first, the date being the market's own local date. Sessions with no close are skipped; raises ValueError on a payload that is not a chart."""
    try:
        result = json.loads(raw)["chart"]["result"][0]
        stamps, closes = result["timestamp"], result["indicators"]["quote"][0]["close"]
        offset = int(result["meta"].get("gmtoffset", 0))
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
        raise ValueError(f"yahoo chart payload not understood: {e!r}") from e
    return [
        (
            datetime.fromtimestamp(t, UTC).date()
            if offset == 0
            else (datetime.fromtimestamp(t, UTC) + timedelta(seconds=offset)).date(),
            float(c),
        )
        for t, c in zip(stamps, closes, strict=True)
        if c
    ]


def gift_reading(candles: Sequence[tuple[datetime, float]]) -> list[tuple[date, float]]:
    """One (day, price) per IST day from minute candles (timestamp, close): the candle that opens at 08:45 IST."""
    return [
        (ts.astimezone(IST).date(), px)
        for ts, px in candles
        if ts.astimezone(IST).time().replace(second=0, microsecond=0) == GIFT_AT
    ]


def store(
    conn: psycopg.Connection,
    symbol: str,
    rows: Sequence[tuple[date, float]],
    source: str,
    now: datetime,
) -> int:
    """Upsert one close per day; returns the rows written."""
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO global_daily (symbol, day, close, source, ingested_at) VALUES (%s,%s,%s,%s,%s)"
            " ON CONFLICT (symbol, day) DO UPDATE SET close=EXCLUDED.close, source=EXCLUDED.source, ingested_at=EXCLUDED.ingested_at",
            [(symbol, d, c, source, now) for d, c in rows],
        )
    return len(rows)


def series(conn: psycopg.Connection, symbol: str) -> list[tuple[date, float]]:
    return [
        (d, float(c))
        for d, c in conn.execute(
            "SELECT day, close FROM global_daily WHERE symbol=%s ORDER BY day", (symbol,)
        ).fetchall()
    ]


def last_session_return(rows: Sequence[tuple[date, float]], before: date) -> float | None:
    """The return, in %, of the last session dated before `before` against the session before it: what has happened overnight when India opens on `before`. None without two sessions."""
    prior = [r for r in rows if r[0] < before]
    if len(prior) < 2 or prior[-2][1] == 0:
        return None
    return 100.0 * (prior[-1][1] / prior[-2][1] - 1)
