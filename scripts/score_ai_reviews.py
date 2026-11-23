# ruff: noqa: E501
"""Score the AI reviews whose horizon (5 sessions) has passed: each is judged against what the stock did (algo.ai_review.scoring) and the NIFTY 500's return over the same sessions is stored beside it.
Makes no request to the model. usage: score_ai_reviews.py [--db URL]. Run nightly after the day's bars are loaded."""

import argparse
import os
import sys

import psycopg

from algo.ai_review import scoring
from algo.core.clock import SystemClock

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
with psycopg.connect(a.db) as conn:
    closed = scoring.score_due(conn, SystemClock().now())
    conn.commit()
    models = [
        r[0] for r in conn.execute("SELECT DISTINCT model FROM ai_review ORDER BY 1").fetchall()
    ]
    print(f"ai reviews scored this run: {closed}")
    for m in models:
        rec = scoring.record(conn, m)
        rate = "n/a" if rec["hit_rate_pct"] is None else f"{rec['hit_rate_pct']:.0f}%"
        print(
            f"  {m}: {rec['hits']} of {rec['scored']} scored calls right ({rate}); {rec['reviews']} reviews in all"
            + ("; unproven until 100 scored" if rec["unproven"] else "")
        )
