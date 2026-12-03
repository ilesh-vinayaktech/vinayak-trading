# ruff: noqa: E501
"""Where the OMS keeps its order events. The OMS appends each event as it happens and replays everything on start, so an order
survives a restart. Values are stored with the sandbox protocol's tags so Decimals and datetimes come back exactly as written.
Paper and live orders share the table but never a broker: the first event of an order names its venue, and a store loads only its own."""

from __future__ import annotations

import json
from typing import Any, Literal, Protocol

import psycopg
from psycopg.types.json import Jsonb

from algo.execution.orders import OrderEvent, State
from algo.sandbox.protocol import dumps, loads


class EventStore(Protocol):
    def append(self, ev: OrderEvent) -> None: ...
    def load(self) -> dict[str, list[OrderEvent]]: ...


class MemoryStore:
    """Nothing is kept: for tests and for runs that do not need to survive."""

    def append(self, ev: OrderEvent) -> None:
        return None

    def load(self) -> dict[str, list[OrderEvent]]:
        return {}


class DbStore:
    def __init__(self, conn: psycopg.Connection, venue: Literal["PAPER", "LIVE"]) -> None:
        self.conn, self.venue = conn, venue

    def append(self, ev: OrderEvent) -> None:
        data = json.loads(dumps(ev.data))
        if ev.seq == 0:
            data["venue"] = self.venue
        self.conn.execute(
            "INSERT INTO oms_event (order_id, seq, ts, state, kind, data) VALUES (%s,%s,%s,%s,%s,%s)",
            (
                ev.order_id,
                ev.seq,
                ev.ts,
                ev.state.value if ev.state else None,
                ev.kind,
                Jsonb(data),
            ),
        )

    def load(self) -> dict[str, list[OrderEvent]]:
        out: dict[str, list[OrderEvent]] = {}
        rows = self.conn.execute(
            "SELECT order_id, seq, ts, state, kind, data FROM oms_event WHERE order_id IN"
            # an order logged before the venue was written is a paper one: no live order had been sent by then
            " (SELECT order_id FROM oms_event WHERE seq=0 AND coalesce(data->>'venue', 'PAPER')=%s) ORDER BY order_id, seq",
            (self.venue,),
        ).fetchall()
        for oid, seq, ts, state, kind, data in rows:
            decoded: dict[str, Any] = loads(json.dumps(data))
            decoded.pop("venue", None)  # the store's own label, not part of the event
            out.setdefault(oid, []).append(
                OrderEvent(oid, seq, ts, State(state) if state else None, kind, decoded)
            )
        return out
