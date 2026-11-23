# ruff: noqa: E501
"""Fill today's holes in live_bar_1m from Kite's one-minute candles (a feed that started late, or was moved to another machine).
usage: backfill_live_bars_today.py [--db URL] [--date YYYY-MM-DD]   (needs the system feed's Kite connection in the portal)
A minute the feed stored complete is left alone; a partial one is replaced by Kite's full candle; a missing one is added. Safe to repeat.
Kite allows 3 historical calls a second, so 2,600 instruments take about 15 minutes."""

import argparse
import os
import sys
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import psycopg

from algo.data.providers.kite import KiteClient, KiteTokenExpired
from algo.data.providers.kite_session import urllib_http
from algo.live.bar_store import token_map
from algo.live.market_calendar import IST
from algo.portal.crypto import KeyRing
from algo.portal.kite_vault import system_feed_credentials

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
ap.add_argument("--date", type=date.fromisoformat, default=None)
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
now = datetime.now(UTC)
day = a.date or now.astimezone(IST).date()
start, end = (
    datetime.combine(day, time(9, 15), IST),
    min(datetime.combine(day, time(15, 30), IST), now - timedelta(minutes=2)),
)
SQL = (
    "INSERT INTO live_bar_1m (instrument_id, ts, open, high, low, close, volume, ticks, partial, built_at)"
    " VALUES (%s,%s,%s,%s,%s,%s,%s,0,false,%s)"
    " ON CONFLICT (instrument_id, ts) DO UPDATE SET open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close,"
    " volume=EXCLUDED.volume, partial=false, built_at=EXCLUDED.built_at WHERE live_bar_1m.partial"
)
with psycopg.connect(a.db, autocommit=True) as conn:
    creds = system_feed_credentials(conn, KeyRing.from_env(os.environ), now=now)
    if creds is None:
        sys.exit("no valid system Kite connection: connect on the portal's Kite page first")
    client = KiteClient(creds[0], creds[1], urllib_http, min_interval=0.34, retries=6)
    tokens = token_map(conn)
    done = rows = 0
    for token, iid in tokens.items():
        try:
            candles = client.historical(token, "minute", start, end)
        except KiteTokenExpired:
            sys.exit("Kite session expired: reconnect and re-run")
        conn.cursor().executemany(
            SQL,
            [
                (
                    iid,
                    c.ts,
                    Decimal(str(c.open)),
                    Decimal(str(c.high)),
                    Decimal(str(c.low)),
                    Decimal(str(c.close)),
                    c.volume,
                    now,
                )
                for c in candles
            ],
        )
        done, rows = done + 1, rows + len(candles)
        if done % 200 == 0:
            print(f"{done}/{len(tokens)} instruments, {rows} candles", flush=True)
    print(f"done: {done} instruments, {rows} candles for {day}")
