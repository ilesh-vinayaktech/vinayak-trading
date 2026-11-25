# ruff: noqa: E501
"""Price alerts on a stock, written in the manual buy's condition language (algo/paper/manual.py) minus `entry`, which needs a buy. `check` runs with the five-minute order job in market
hours: an ACTIVE alert whose condition holds on a fresh live price turns TRIGGERED once; re-arming makes it ACTIVE again. An alert only tells: it never creates an order."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from algo.paper import manual

MAX_ALERTS = 100  # per user


class AlertError(ValueError):
    pass


class NoSuchStock(AlertError):
    pass


def validate(conditions: Any) -> list[dict[str, str]]:
    try:
        out = manual.validate(conditions)
    except manual.ManualError as e:
        raise AlertError(str(e).replace("exit conditions", "alert conditions")) from None
    if any(c[side].startswith("entry") for c in out for side in ("left", "right")):
        raise AlertError(
            "an alert has no buy price: use a price, a previous-day level or an indicator"
        )
    return out


def create(
    conn: psycopg.Connection, user_id: UUID, *, iid: int, conditions: Any, now: datetime
) -> UUID:
    conds = validate(conditions)
    if conn.execute("SELECT 1 FROM instrument WHERE instrument_id=%s", (iid,)).fetchone() is None:
        raise NoSuchStock("no such stock")
    held = conn.execute("SELECT count(*) FROM price_alert WHERE user_id=%s", (user_id,)).fetchone()
    if held and held[0] >= MAX_ALERTS:
        raise AlertError(f"you can keep at most {MAX_ALERTS} alerts")
    row = conn.execute(
        "INSERT INTO price_alert (user_id, instrument_id, conditions, created_at) VALUES (%s,%s,%s,%s) RETURNING alert_id",
        (user_id, iid, Jsonb(conds), now),
    ).fetchone()
    assert row is not None
    return UUID(str(row[0]))


KEYS = (
    "alert_id",
    "instrument_id",
    "symbol",
    "conditions",
    "status",
    "trigger_detail",
    "created_at",
    "triggered_at",
)


def list_alerts(
    conn: psycopg.Connection, user_id: UUID, *, instrument_id: int | None = None
) -> list[dict[str, Any]]:
    """The user's alerts, fired ones first (newest firing first), then the waiting ones (newest first)."""
    rows = conn.execute(
        "SELECT a.alert_id, a.instrument_id, i.symbol, a.conditions, a.status, a.trigger_detail, a.created_at, a.triggered_at"
        " FROM price_alert a JOIN instrument i USING (instrument_id) WHERE a.user_id=%s AND (%s::bigint IS NULL OR a.instrument_id=%s)"
        " ORDER BY a.triggered_at DESC NULLS LAST, a.created_at DESC",
        (user_id, instrument_id, instrument_id),
    ).fetchall()
    return [dict(zip(KEYS, r, strict=True)) for r in rows]


def rearm(conn: psycopg.Connection, user_id: UUID, alert_id: UUID) -> bool:
    return (
        conn.execute(
            "UPDATE price_alert SET status='ACTIVE', trigger_detail=NULL, triggered_at=NULL WHERE alert_id=%s AND user_id=%s",
            (alert_id, user_id),
        ).rowcount
        == 1
    )


def remove(conn: psycopg.Connection, user_id: UUID, alert_id: UUID) -> bool:
    return (
        conn.execute(
            "DELETE FROM price_alert WHERE alert_id=%s AND user_id=%s", (alert_id, user_id)
        ).rowcount
        == 1
    )


def check(conn: psycopg.Connection, now: datetime) -> int:
    """Fire every ACTIVE alert whose condition holds now; returns how many fired. A stock without a fresh live price decides nothing."""
    fired = 0
    snaps: dict[int, manual.Snapshot | None] = {}
    for alert_id, iid, conds in conn.execute(
        "SELECT alert_id, instrument_id, conditions FROM price_alert WHERE status='ACTIVE' ORDER BY instrument_id, created_at"
    ).fetchall():
        if iid not in snaps:
            snaps[iid] = manual.snapshot(conn, iid, now)
        snap = snaps[iid]
        why = None if snap is None else manual.first_true(conds, snap, None)
        if why is None:
            continue
        fired += conn.execute(
            "UPDATE price_alert SET status='TRIGGERED', trigger_detail=%s, triggered_at=%s WHERE alert_id=%s AND status='ACTIVE'",
            (why, now, alert_id),
        ).rowcount
    return fired
