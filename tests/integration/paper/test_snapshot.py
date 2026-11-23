"""The account marked at the latest prices: what each holding is worth, the cash and the equity, the same way for the summary, the order screen and Telegram."""

from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.paper import book, snapshot
from tests.support.bt import put_bars
from tests.support.portal import add_user

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 11, 10, 0, tzinfo=UTC)
DAY = date(2026, 11, 11)


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = {s: repo.add_instrument(x, s) for s in ("AAA", "BBB")}
    uid = add_user(conn, SimClock(NOW), "TRADER", "jane@example.com")
    book.create_account(
        conn, uid, strategy_id="s", params={}, initial_cash=D(100_000), started_on=DAY, now=NOW
    )
    return conn, uid, ids


def buy(conn, uid, iid, qty, price):
    book.record_fill(
        conn,
        uid,
        day=DAY,
        side="BUY",
        iid=iid,
        qty=D(qty),
        price=D(price),
        commission=D(0),
        charges=[],
        ref=f"r{iid}",
        now=NOW,
    )


def test_holdings_are_valued_at_the_latest_close_and_cash_and_equity_follow(env):
    conn, uid, ids = env
    put_bars(conn, ids["AAA"], {DAY: D("210")})
    buy(conn, uid, ids["AAA"], 100, 200)
    m = snapshot.marked(conn, uid, NOW)
    assert (m.cash, m.equity) == (D(80_000), D(101_000))  # 100 shares now worth 21,000
    assert m.values == {"AAA": D(21_000)} and m.ids == {"AAA": ids["AAA"]}


def test_a_holding_with_no_price_yet_is_valued_at_its_cost_not_zero(env):
    conn, uid, ids = env
    buy(conn, uid, ids["BBB"], 10, 50)
    m = snapshot.marked(conn, uid, NOW)
    assert m.values == {"BBB": D(500)} and m.equity == D(100_000)


def test_an_empty_account_is_all_cash(env):
    conn, uid, _ = env
    m = snapshot.marked(conn, uid, NOW)
    assert (m.values, m.cash, m.equity) == ({}, D(100_000), D(100_000))
