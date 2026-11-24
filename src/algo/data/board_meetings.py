# ruff: noqa: E501
"""Board meetings NSE companies have announced (corporate-board-meetings): results and other business, weeks ahead. Information only: the table is replaced whole by each load, so a
meeting that moved leaves no stale copy. `upcoming_within` returns them in the shape of announced corporate actions (`ex_date` holds the MEETING date), so every screen that warns about an
ex-date warns about a results meeting with no extra code."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg

from algo.data.corporate_actions import _instrument_at

URL = "https://www.nseindia.com/api/corporate-board-meetings"
WARM = "https://www.nseindia.com/companies-listing/corporate-filings-board-meetings"


@dataclass(frozen=True)
class Meeting:
    symbol: str
    day: date
    kind: str  # results | meeting
    purpose: str
    description: str
    announced_at: datetime | None


def _day(v: Any) -> date | None:
    try:
        return datetime.strptime(str(v), "%d-%b-%Y").replace(tzinfo=UTC).date()
    except ValueError:
        return None


def parse(raw: bytes) -> list[Meeting]:
    """NSE's list; a row without a symbol or a readable date is skipped."""
    out = []
    for r in json.loads(raw):
        day, sym = _day(r.get("bm_date")), r.get("bm_symbol")
        if day is None or not sym:
            continue
        purpose = str(r.get("bm_purpose") or "").strip()
        desc = str(r.get("bm_desc") or "").strip()
        try:
            at = datetime.strptime(str(r.get("bm_timestamp")), "%d-%b-%Y %H:%M:%S").replace(
                tzinfo=UTC
            )
        except ValueError:
            at = None
        kind = "results" if "result" in f"{purpose} {desc}".lower() else "meeting"
        out.append(Meeting(sym, day, kind, purpose, desc, at))
    return out


def load(conn: psycopg.Connection, raw: bytes, today: date, now: datetime) -> tuple[int, list[str]]:
    """Replace the table with the meetings from today on. Returns (rows stored, symbols we do not know)."""
    stored, unknown = 0, set()
    with conn.transaction():
        conn.execute("DELETE FROM board_meeting_upcoming")
        for m in parse(raw):
            if m.day < today:
                continue
            iid = _instrument_at(conn, m.symbol, m.day)
            if iid is None:
                unknown.add(m.symbol)
                continue
            stored += conn.execute(
                "INSERT INTO board_meeting_upcoming (instrument_id, meeting_date, kind, purpose, description, announced_at, fetched_at)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (iid, m.day, m.kind, m.purpose, m.description, m.announced_at, now),
            ).rowcount
    return stored, sorted(unknown)


def upcoming_within(
    conn: psycopg.Connection, instrument_ids: Sequence[int], today: date, days: int
) -> dict[int, list[dict[str, Any]]]:
    """Meetings from today up to `days` ahead per instrument, soonest first, shaped like an announced action."""
    if not instrument_ids:
        return {}
    out: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for iid, day, kind, purpose, desc in conn.execute(
        "SELECT instrument_id, meeting_date, kind, purpose, description FROM board_meeting_upcoming"
        " WHERE instrument_id = ANY(%s) AND meeting_date >= %s AND meeting_date <= %s ORDER BY meeting_date, kind",
        (list(instrument_ids), today, today + timedelta(days=days)),
    ):
        out[int(iid)].append(
            {
                "ex_date": day,
                "kind": kind,
                "status": "ok",
                "num": None,
                "den": None,
                "amount": None,
                "subject": desc or purpose,
            }
        )
    return dict(out)
