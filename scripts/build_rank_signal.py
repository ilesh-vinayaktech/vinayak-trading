# ruff: noqa: E501
"""Make the rank signal (algo.market.rank_signal): the BUY / HOLD / WATCH / SELL call of the frozen rule for every bar day not called yet, training the year's model first when it is missing.
usage: build_rank_signal.py [--db URL] [--backfill-from YYYY-MM-DD]
Run each trading morning before the open, after the US closes are fetched (the `rank-signal-morning` job): a day's call needs the US close of the same calendar day. The first run makes the whole
history from 2019-01-01 (some minutes: it trains one model per year). `--backfill-from` drops the stored signals from that day on and makes them again, one unbroken walk-forward run.
Exit 1 when the day cannot be called yet or nothing could be scored (the job runner retries and alerts); 0 otherwise."""

import argparse
import os
import sys
from datetime import UTC, date, datetime

import psycopg

from algo.data.store.migrate import migrate
from algo.market import rank_signal

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
ap.add_argument(
    "--backfill-from",
    type=date.fromisoformat,
    help="drop the stored signals from this day on and make them again",
)
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
now = datetime.now(UTC)
with psycopg.connect(a.db) as conn:
    migrate(conn)
    if a.backfill_from:
        out = rank_signal.backfill(conn, a.backfill_from, now, progress=print)
    else:
        out = rank_signal.nightly(conn, now, progress=print)
    conn.commit()
print(f"rank signal: {out.status}: {out.detail}")
sys.exit(1 if out.status in ("no_bars", "too_little_history", "waiting") else 0)
