"""NSE pages saved by hand in a browser load through the same parsers as the scheduled jobs."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from algo.data.lake import LocalLake
from algo.data.nse_saved import links, load_saved
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 3, 16, 0, tzinfo=UTC)
FIIDII = [
    {"buyValue": "16532.23", "category": "DII", "date": "03-Dec-2026", "netValue": "18.03", "sellValue": "16514.2"},
    {"buyValue": "12994.81", "category": "FII/FPI", "date": "03-Dec-2026", "netValue": "-1096.08", "sellValue": "14090.89"},
]  # fmt: skip
ACTIONS = [
    {"symbol": "TCS", "series": "EQ", "subject": "Dividend - Rs 10 Per Share", "exDate": "10-Dec-2026", "recDate": "10-Dec-2026"}
]  # fmt: skip
MEETINGS = [
    {"bm_symbol": "TCS", "bm_date": "09-Dec-2026", "bm_purpose": "Financial Results", "bm_desc": "", "bm_timestamp": "01-Dec-2026 10:00:00"}
]  # fmt: skip


@pytest.fixture
def env(conn, tmp_path):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    repo.add_alias(repo.add_instrument(x, "TCS"), "nse", "TCS", date(1990, 1, 1))
    return conn, LocalLake(tmp_path)


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


@pytest.mark.parametrize(
    ("rows", "table", "dataset", "n"),
    [
        (FIIDII, "nse_fii_dii", "fii_dii", 2),
        (ACTIONS, "corporate_action_upcoming", "corporate_actions_window", 1),
        (MEETINGS, "board_meeting_upcoming", "board_meetings", 1),
    ],
)
def test_each_saved_page_is_recognised_stored_and_kept_in_the_lake(env, rows, table, dataset, n):
    conn, lake = env
    message = load_saved(conn, lake, json.dumps(rows).encode(), NOW, NOW)
    assert message.startswith(dataset)
    assert count(conn, table) == n
    assert lake.latest("nse", dataset) is not None


@pytest.mark.parametrize("raw", [b"<html>Access Denied</html>", b"[]", b'[{"a": 1}]', b'{"a": 1}'])
def test_anything_else_is_refused_and_nothing_is_wiped(env, raw):
    conn, lake = env
    load_saved(conn, lake, json.dumps(MEETINGS).encode(), NOW, NOW)
    with pytest.raises(ValueError, match="not a saved NSE page"):
        load_saved(conn, lake, raw, NOW, NOW)
    assert count(conn, "board_meeting_upcoming") == 1


def test_an_old_file_may_not_replace_newer_upcoming_lists_but_fii_dii_may_load(env):
    conn, lake = env
    old = NOW - timedelta(hours=25)
    with pytest.raises(ValueError, match="older than a day"):
        load_saved(conn, lake, json.dumps(MEETINGS).encode(), old, NOW)
    assert load_saved(conn, lake, json.dumps(FIIDII).encode(), old, NOW).startswith("fii_dii")


def test_links_cover_the_same_windows_as_the_daily_jobs():
    assert links(date(2026, 12, 3)) == [
        "https://www.nseindia.com/api/fiidiiTradeReact",
        "https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date=19-11-2026&to_date=02-04-2027",
        "https://www.nseindia.com/api/corporate-board-meetings?index=equities&from_date=03-12-2026&to_date=02-04-2027",
    ]
