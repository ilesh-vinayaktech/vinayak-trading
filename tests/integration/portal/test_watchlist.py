from datetime import UTC, datetime
from decimal import Decimal as D

import pytest

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.portal import watchlist
from tests.support.portal import add_user

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 23, 5, 0, tzinfo=UTC)


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = {s: repo.add_instrument(x, s) for s in ("AAA", "BBB", "CCC")}
    clock = SimClock(NOW)
    a, b = (add_user(conn, clock, "TRADER", f"u{n}@example.com", name=f"User {n}") for n in (1, 2))
    return conn, a, b, ids


def test_adding_normalises_the_symbol_records_the_price_and_is_idempotent(env):
    conn, a, _, ids = env
    conn.execute(
        "INSERT INTO live_quote (instrument_id, ltp, updated_at) VALUES (%s,123.45,%s)",
        (ids["AAA"], NOW),
    )
    assert watchlist.add(conn, a, " aaa ", NOW) == ("AAA", D("123.45"), True)
    assert watchlist.add(conn, a, "AAA", NOW) == (
        "AAA",
        D("123.45"),
        False,
    )  # already there: nothing changes
    assert [(i[1], i[4]) for i in watchlist.items(conn, a)] == [("AAA", D("123.45"))]


def test_an_unknown_or_delisted_stock_and_a_full_list_are_refused(env, monkeypatch):
    conn, a, _, ids = env
    with pytest.raises(watchlist.NoSuchStock, match="no listed stock NOPE"):
        watchlist.add(conn, a, "nope", NOW)
    conn.execute(
        "UPDATE instrument SET delisted_on='2026-01-01' WHERE instrument_id=%s", (ids["CCC"],)
    )
    with pytest.raises(watchlist.NoSuchStock):
        watchlist.add(conn, a, "CCC", NOW)
    monkeypatch.setattr(watchlist, "MAX_WATCHED", 1)
    watchlist.add(conn, a, "AAA", NOW)
    with pytest.raises(watchlist.WatchlistFull, match="at most 1 stocks"):
        watchlist.add(conn, a, "BBB", NOW)


def test_a_list_is_personal_newest_first_and_removing_says_whether_anything_went(env):
    conn, a, b, ids = env
    watchlist.add(conn, a, "AAA", NOW)
    watchlist.add(conn, a, "BBB", NOW.replace(hour=6))
    assert [i[1] for i in watchlist.items(conn, a)] == ["BBB", "AAA"]
    assert watchlist.items(conn, b) == []
    assert watchlist.remove_symbol(conn, b, "AAA") is False  # not b's
    assert watchlist.remove_symbol(conn, a, "aaa") is True
    assert watchlist.remove(conn, a, ids["BBB"]) is True
    assert watchlist.remove(conn, a, ids["BBB"]) is False
    assert watchlist.items(conn, a) == []
