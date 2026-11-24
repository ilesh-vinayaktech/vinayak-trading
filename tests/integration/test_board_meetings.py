"""The daily board-meetings load: today's and later meetings replace the table whole, and the warning lists show them beside announced ex-dates."""

import json
from datetime import UTC, date, datetime

import pytest

from algo.data.board_meetings import load
from algo.data.corporate_actions import upcoming_within
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate

pytestmark = pytest.mark.integration
TODAY = date(2026, 11, 24)
NOW = datetime(2026, 11, 24, 13, 0, tzinfo=UTC)


def raw(*rows):
    return json.dumps(
        [
            {
                "bm_symbol": s,
                "bm_date": d,
                "bm_purpose": p,
                "bm_desc": "",
                "bm_timestamp": "01-Nov-2026 10:00:00",
            }
            for s, d, p in rows
        ]
    ).encode()


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = {}
    for s in ("RELIANCE", "TCS"):
        ids[s] = repo.add_instrument(x, s)
        repo.add_alias(ids[s], "nse", s, date(1990, 1, 1))
    return conn, ids


def test_load_keeps_today_and_later_replaces_the_table_whole_and_reports_unknown_symbols(env):
    conn, ids = env
    first = raw(
        ("RELIANCE", "27-Nov-2026", "Financial Results"),
        ("TCS", "20-Nov-2026", "Financial Results"),
        ("NOPE", "27-Nov-2026", "Dividend"),
    )
    assert load(conn, first, TODAY, NOW) == (1, ["NOPE"])  # the meeting already held is not kept
    load(
        conn, raw(("RELIANCE", "01-Dec-2026", "Financial Results")), TODAY, NOW
    )  # the meeting moved
    rows = conn.execute("SELECT meeting_date, kind FROM board_meeting_upcoming").fetchall()
    assert rows == [(date(2026, 12, 1), "results")]


def test_a_meeting_shows_in_the_announced_list_beside_an_ex_date_inside_the_window_only(env):
    conn, ids = env
    load(
        conn,
        raw(
            ("RELIANCE", "27-Nov-2026", "Financial Results"),
            ("RELIANCE", "30-Jan-2027", "Dividend"),
        ),
        TODAY,
        NOW,
    )
    conn.execute(
        "INSERT INTO corporate_action_upcoming (instrument_id, ex_date, kind, status, amount, subject, fetched_at) VALUES (%s,%s,'dividend','ok',5,'Dividend - Rs 5',%s)",
        (ids["RELIANCE"], date(2026, 11, 25), NOW),
    )
    got = upcoming_within(conn, [ids["RELIANCE"], ids["TCS"]], TODAY, 10)
    assert [(u["ex_date"], u["kind"]) for u in got[ids["RELIANCE"]]] == [
        (date(2026, 11, 25), "dividend"),
        (date(2026, 11, 27), "results"),
    ]
    assert ids["TCS"] not in got
