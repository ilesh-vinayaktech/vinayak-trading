# ruff: noqa: E501
"""Make the momentum x delivery signal (algo.market.momentum_signal): the BUY / HOLD / SELL calls of the frozen rule for every stock, remade whole from the bars and stored.
usage: build_momentum_signal.py [--db URL]
Run nightly after the day's bars are loaded (part of the `market-zone` job). Takes about a minute. Exit 1 when nothing could be made for lack of bars or history (the job runner alerts); 0 otherwise."""

import argparse
import os
import sys

import psycopg

from algo.data.store.migrate import migrate
from algo.market import momentum_signal

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
with psycopg.connect(a.db) as conn:
    migrate(conn)
    out = momentum_signal.nightly(conn)
    conn.commit()
print(f"momentum signal: {out.status}: {out.detail}")
sys.exit(1 if out.status in ("no_bars", "too_little_history") else 0)
