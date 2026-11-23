"""The impact of the orders waiting for an answer, from the database: only pending and unexpired orders, each worked out against the account as marked now."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.paper import book, pending_impact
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
    clock = SimClock(NOW)
    users = [add_user(conn, clock, "TRADER", f"u{n}@example.com") for n in (1, 2)]
    for u in users:
        book.create_account(
            conn, u, strategy_id="s", params={}, initial_cash=D(100_000), started_on=DAY, now=NOW
        )
    return conn, users, ids


def order(conn, key, iid, qty=10, status="PENDING", side="BUY", expires=NOW + timedelta(hours=20)):
    return conn.execute(
        "INSERT INTO paper_order (user_id, decision_day, instrument_id, side, qty, ref_price, reason, status, created_at, not_before, expires_at)"
        " VALUES (%s,%s,%s,%s,%s,100,'r',%s,%s,%s,%s) RETURNING order_id",
        (key, DAY, iid, side, qty, status, NOW, NOW, expires),
    ).fetchone()[0]


def test_only_this_accounts_pending_unexpired_orders_are_worked_out(env):
    conn, (a, b), ids = env
    waiting = order(conn, a, ids["AAA"])
    order(conn, a, ids["AAA"], status="REJECTED")
    order(
        conn, a, ids["AAA"], expires=NOW - timedelta(minutes=1)
    )  # pending on paper but past its time
    order(conn, b, ids["BBB"])  # someone else's
    got = pending_impact.for_pending(conn, a, NOW)
    assert list(got) == [str(waiting)]
    assert pending_impact.for_pending(conn, b, NOW).keys() != got.keys()


def test_an_account_with_nothing_waiting_has_nothing_to_show(env):
    conn, (a, _), _ = env
    assert pending_impact.for_pending(conn, a, NOW) == {}


def test_the_order_is_measured_against_the_account_as_it_is_now_and_its_industry(env):
    conn, (a, _), ids = env
    put_bars(conn, ids["AAA"], {DAY: D("210")})
    book.record_fill(
        conn,
        a,
        day=DAY,
        side="BUY",
        iid=ids["AAA"],
        qty=D(100),
        price=D(200),
        commission=D(0),
        charges=[],
        ref="r",
        now=NOW,
    )  # Rs 21,000 now; cash 80,000; equity 101,000
    for sym in ("AAA", "BBB"):
        conn.execute(
            "INSERT INTO instrument_sector (instrument_id, sector, effective_from, source_sha256, ingested_at) VALUES (%s,'Banks',%s,'x',now())",
            (ids[sym], date(2026, 1, 1)),
        )
    oid = order(conn, a, ids["BBB"], qty=100)  # Rs 10,000 more, into the same industry
    i = pending_impact.for_pending(conn, a, NOW)[str(oid)]
    assert i["value"] == pytest.approx(10_000) and i["pct_of_equity"] == pytest.approx(
        100 * 10_000 / 101_000
    )
    assert (
        i["industry"] == "Banks"
        and i["industry_pct_before"] == pytest.approx(100 * 21_000 / 101_000)
        and i["industry_pct_after"] == pytest.approx(100 * 31_000 / 101_000)
    )
    assert i["cash_pct_after"] == pytest.approx(100 * 70_000 / 101_000)
    assert (
        i["risk_if_stopped"] is None
    )  # BBB has no price history, so there is no ATR to put a stop on: nothing is invented
    assert any("Banks would be 30.7% of the account" in w for w in i["warnings"])
