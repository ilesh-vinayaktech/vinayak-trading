# ruff: noqa: E501
"""Scoring the AI reviews once the horizon has passed, and the running record shown beside every new one. A review is judged on the stock's own close-to-close return over `horizon_days` sessions
(`score.hit`); the NIFTY 500's return over the same sessions is stored for analysis. A split or bonus inside the window makes the return meaningless, so that review is closed with no verdict (hit is NULL
and it is never counted). Reviews not yet `horizon_days` sessions old are left alone."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg

from algo.ai_review import score

MIN_FOR_A_RECORD = 100  # fewer scored calls than this and the record is labelled unproven
BUCKETS = (("under 50", 0, 49), ("50 to 69", 50, 69), ("70 and over", 70, 100))


def score_due(conn: psycopg.Connection, now: datetime) -> int:
    """Score every review whose horizon has passed; returns how many were closed."""
    due = conn.execute(
        "SELECT review_id, instrument_id, as_of, horizon_days, direction FROM ai_review WHERE scored_at IS NULL AND as_of < %s::date ORDER BY as_of LIMIT 2000",
        (now,),
    ).fetchall()
    closed = 0
    for rid, iid, as_of, horizon, direction in due:
        bars = conn.execute(
            "SELECT d, close FROM (SELECT DISTINCT ON (ts) (ts AT TIME ZONE 'Asia/Kolkata')::date AS d, ts, close::float8 AS close FROM bar_1d WHERE instrument_id=%s AND source='nse' AND (ts AT TIME ZONE 'Asia/Kolkata')::date >= %s ORDER BY ts, dataset_version DESC) x ORDER BY d LIMIT %s",
            (iid, as_of, horizon + 1),
        ).fetchall()
        if len(bars) <= horizon or bars[0][0] != as_of:
            continue  # not due yet (or the review day has no bar to measure from)
        (d0, c0), (d1, c1) = bars[0], bars[horizon]
        split = conn.execute(
            "SELECT 1 FROM corporate_action WHERE instrument_id=%s AND kind IN ('split','bonus') AND status='ok' AND ex_date > %s AND ex_date <= %s LIMIT 1",
            (iid, d0, d1),
        ).fetchone()
        if split is not None:
            conn.execute("UPDATE ai_review SET scored_at=%s WHERE review_id=%s", (now, rid))
            closed += 1
            continue
        ret = c1 / c0 - 1
        m = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT trade_date, close::float8 FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 500' AND trade_date = ANY(%s)",
                ([d0, d1],),
            ).fetchall()
        }
        mret = m[d1] / m[d0] - 1 if d0 in m and d1 in m and m[d0] else None
        conn.execute(
            "UPDATE ai_review SET scored_at=%s, stock_return=%s, market_return=%s, hit=%s WHERE review_id=%s",
            (now, ret, mret, score.hit(direction, ret), rid),
        )
        closed += 1
    return closed


def record(conn: psycopg.Connection, model: str) -> dict[str, Any]:
    """How this model's calls have turned out so far, overall and by how sure it said it was."""
    total = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE hit IS NOT NULL), count(*) FILTER (WHERE hit) FROM ai_review WHERE model=%s",
        (model,),
    ).fetchone()
    assert total is not None
    reviews, scored, hits = int(total[0]), int(total[1]), int(total[2])
    buckets = []
    for label, lo, hi in BUCKETS:
        b = conn.execute(
            "SELECT count(*) FILTER (WHERE hit IS NOT NULL), count(*) FILTER (WHERE hit) FROM ai_review WHERE model=%s AND confidence BETWEEN %s AND %s",
            (model, lo, hi),
        ).fetchone()
        assert b is not None
        buckets.append({"label": label, "scored": int(b[0]), "hits": int(b[1])})
    return {
        "model": model,
        "reviews": reviews,
        "scored": scored,
        "hits": hits,
        "hit_rate_pct": 100 * hits / scored if scored else None,
        "by_confidence": buckets,
        "unproven": scored < MIN_FOR_A_RECORD,
        "needed": MIN_FOR_A_RECORD,
    }
