# ruff: noqa: E501
"""Make the rise-odds basket signal (algo.market.rise_tilt, rule D): the BUY / HOLD / SELL calls of the frozen weekly rule for every stock, remade whole from the stored rise odds and stored.
usage: build_rise_tilt.py [--db URL]
Run nightly after the day's rise odds are made (part of the `market-zone` job, after build_rise_odds.py). Takes seconds. Exit 1 when there are no stored rise odds (the job runner alerts); 0 otherwise."""

import argparse
import os
import sys

import psycopg

from algo.data.store.migrate import migrate
from algo.market import rise_tilt

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
with psycopg.connect(a.db) as conn:
    migrate(conn)
    out = rise_tilt.nightly(conn)
    conn.commit()
print(f"rise tilt: {out.status}: {out.detail}")
sys.exit(1 if out.status in ("no_bars", "too_little_history") else 0)
