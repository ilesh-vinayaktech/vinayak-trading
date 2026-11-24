# ruff: noqa: E501
"""A manual buy with exit rules, end to end through the real orders, book and OMS: the buy fills, the rule trips, a sale is only PROPOSED and
the owner answers it. ENGINEERING_TEST_ONLY: synthetic prices."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from uuid import UUID

import pytest

from algo.backtest.costs.policy import CostModel
from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.paper import book, manual, orders
from tests.support.portal import add_user

pytestmark = pytest.mark.integration
COST = CostModel("test-flat", D(10), D(0), False)
OPEN = datetime(2026, 11, 13, 3, 45, tzinfo=UTC)  # Friday 09:15 IST
T0 = OPEN + timedelta(minutes=30)
CONDS = [
    {"left": "price", "op": "<", "right": "prev_low"},
    {"left": "price", "op": "<", "right": "entry:-5"},
]


def minute(n):
    return OPEN + timedelta(minutes=n)


def quote(conn, iid, ltp, at, *, low=None):
    conn.execute(
        "INSERT INTO live_quote (instrument_id, ltp, day_open, day_high, day_low, volume, updated_at) VALUES (%s,%s,%s,%s,%s,1000,%s)"
        " ON CONFLICT (instrument_id) DO UPDATE SET ltp=EXCLUDED.ltp, day_low=EXCLUDED.day_low, updated_at=EXCLUDED.updated_at",
        (iid, ltp, ltp, ltp, low or ltp, at),
    )


def live_bar(conn, iid, n, price):
    conn.execute(
        "INSERT INTO live_bar_1m (instrument_id, ts, open, high, low, close, volume, ticks, partial, built_at) VALUES (%s,%s,%s,%s,%s,%s,1000,5,false,%s)",
        (iid, minute(n), price, price, price, price, minute(n)),
    )


def day_bar(conn, iid, d, low, high, close):
    conn.execute(
        "INSERT INTO bar_1d (instrument_id,ts,open,high,low,close,volume,source,adjusted_through,dataset_version,ingested_at)"
        " VALUES (%s,%s,%s,%s,%s,%s,1000,'kite',%s,1,%s)",
        (
            iid,
            datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC),
            close,
            high,
            low,
            close,
            date(2026, 11, 1),
            OPEN,
        ),
    )


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    iid = repo.add_instrument(x, "AAA")
    repo.add_terms(iid, date(2000, 1, 1), None, D(1), D("0.05"), D(1))
    jane = add_user(conn, SimClock(OPEN), "TRADER", "jane@example.com")
    book.create_account(conn, jane, strategy_id="trend_pullback", params={}, initial_cash=D(100_000), started_on=date(2026, 11, 2), now=OPEN)  # fmt: skip
    day_bar(
        conn, iid, date(2026, 11, 12), low=195, high=210, close=200
    )  # the last finished session: low 195
    quote(conn, iid, 200, T0)
    return conn, jane, iid


def bought(env, conds=CONDS):
    """A buy of 100 made at T0 and filled at 200 a minute later; returns (conn, user, iid, trade_id)."""
    conn, jane, iid = env
    tid = manual.create(conn, jane, iid=iid, qty=D(100), conditions=conds, now=T0)
    live_bar(conn, iid, 31, 200)
    orders.fill_due(conn, minute(33), cost=COST, slippage_bps=D(0))
    return conn, jane, iid, tid


def trade(conn, tid):
    return conn.execute(
        "SELECT status, entry_price, trigger_detail FROM manual_trade WHERE trade_id=%s", (tid,)
    ).fetchone()


def sells(conn, iid):
    return conn.execute(
        "SELECT order_id, status, qty, reason FROM paper_order WHERE instrument_id=%s AND side='SELL'",
        (iid,),
    ).fetchall()


def test_a_buy_that_fills_is_watched_and_a_sale_is_proposed_only_when_a_rule_trips_and_only_after_the_owner_says_yes(
    env,
):
    conn, jane, iid, tid = bought(env)
    assert trade(conn, tid)[0] == "WAITING"  # nothing is watched before the check sees the fill
    assert manual.check(conn, minute(34)) == 0
    assert trade(conn, tid)[:2] == ("OPEN", D(200))
    assert (
        manual.watched(conn, jane) == {iid} and sells(conn, iid) == []
    )  # 200 is above the previous low 195 and entry -5% (190)
    quote(conn, iid, 194, minute(40))  # under the previous session's low
    assert manual.check(conn, minute(41)) == 1
    [(oid, st, qty, reason)] = sells(conn, iid)
    assert (st, qty) == (
        "PENDING",
        D(100),
    ) and reason == "manual exit: price 194.00 < prev_low 195.00"  # asked, not sold
    assert (
        trade(conn, tid)[0] == "TRIGGERED" and manual.check(conn, minute(42)) == 0
    )  # one question at a time
    orders.approve(conn, oid, user_id=jane, now=minute(43))
    live_bar(conn, iid, 44, 194)
    orders.fill_due(conn, minute(45), cost=COST, slippage_bps=D(0))
    manual.check(conn, minute(46))
    assert trade(conn, tid)[0] == "CLOSED" and manual.watched(conn, jane) == set()
    assert book.load(conn, jane).quantities().get(iid, D(0)) == 0


def test_saying_no_is_not_asked_again_today_but_is_asked_tomorrow(env):
    conn, jane, iid, tid = bought(env)
    manual.check(conn, minute(34))
    quote(conn, iid, 180, minute(40))
    manual.check(conn, minute(41))
    [(oid, *_)] = sells(conn, iid)
    orders.reject(conn, oid, user_id=jane, now=minute(42))
    assert manual.check(conn, minute(43)) == 0 and trade(conn, tid)[0] == "OPEN"
    assert manual.check(conn, minute(60)) == 0  # still under the stop, still quiet
    quote(conn, iid, 180, OPEN + timedelta(days=3, minutes=30))  # Monday
    assert (
        manual.check(conn, OPEN + timedelta(days=3, minutes=31)) == 1 and len(sells(conn, iid)) == 2
    )


def test_a_stale_price_decides_nothing(env):
    conn, jane, iid, tid = bought(env)
    quote(conn, iid, 150, minute(40))
    assert manual.check(conn, minute(40) + manual.STALE + timedelta(minutes=1)) == 0
    assert sells(conn, iid) == []


def test_indicator_and_level_rules(env):
    conn, jane, iid = env
    for k in range(40):  # a steady climb: RSI is high, the price is above the 20-day average
        d = date(2026, 11, 12) - timedelta(days=60 - k)
        day_bar(conn, iid, d, low=100 + k, high=101 + k, close=100 + k + D("0.5"))
    quote(conn, iid, 200, T0)
    _, _, _, tid = bought((conn, jane, iid), [{"left": "rsi:14", "op": ">", "right": "70"}])
    assert manual.check(conn, minute(34)) == 1
    assert sells(conn, iid)[0][3].startswith("manual exit: rsi:14 ")


def test_a_buy_the_account_cannot_afford_fails_at_the_fill_and_is_never_watched(env):
    conn, jane, iid = env
    tid = manual.create(
        conn, jane, iid=iid, qty=D(10_000), conditions=CONDS, now=T0
    )  # 2 million of a 100k account: the book refuses it when it fills
    live_bar(conn, iid, 31, 200)
    orders.fill_due(conn, minute(33), cost=COST, slippage_bps=D(0))
    manual.check(conn, minute(34))
    assert trade(conn, tid)[0] == "CANCELLED" and trade(conn, tid)[2] == "the buy was failed"
    assert (
        manual.watched(conn, jane) == set()
        and book.load(conn, jane).quantities().get(iid, D(0)) == 0
    )
    with pytest.raises(manual.ManualError, match="multiple"):
        manual.create(conn, jane, iid=iid, qty=D("1.5"), conditions=CONDS, now=T0)


def test_cancelling_stops_the_watch_and_withdraws_a_proposed_sale(env):
    conn, jane, iid, tid = bought(env)
    with pytest.raises(manual.ManualError, match="no such"):
        manual.cancel(conn, jane, UUID(int=0), T0)
    manual.check(conn, minute(34))
    quote(conn, iid, 180, minute(40))
    manual.check(conn, minute(41))
    manual.cancel(conn, jane, tid, minute(42))
    assert trade(conn, tid)[0] == "CANCELLED" and sells(conn, iid)[0][1] == "REJECTED"
    with pytest.raises(manual.ManualError, match="cancelled"):
        manual.cancel(conn, jane, tid, minute(43))


def test_an_unfilled_buy_is_dropped_and_listed_with_its_order_status(env):
    conn, jane, iid, tid = bought(env)
    manual.check(conn, minute(34))
    tid2 = manual.create(conn, jane, iid=iid, qty=D(5), conditions=CONDS, now=minute(50))
    with pytest.raises(manual.ManualError, match="not filled"):
        manual.cancel(conn, jane, tid2, minute(50))
    conn.execute(
        "UPDATE paper_order SET status='EXPIRED' WHERE order_id=(SELECT entry_order_id FROM manual_trade WHERE trade_id=%s)",
        (tid2,),
    )
    manual.check(conn, minute(51))
    assert trade(conn, tid2)[0] == "CANCELLED"
    rows = {r["trade_id"]: r for r in manual.list_trades(conn, jane, instrument_id=iid)}
    assert (
        rows[tid2]["symbol"] == "AAA"
        and rows[tid2]["entry_status"] == "EXPIRED"
        and rows[tid]["status"] == "OPEN"
    )


def test_shares_sold_elsewhere_end_the_watch(env):
    conn, jane, iid, tid = bought(env)
    manual.check(conn, minute(34))
    book.record_fill(
        conn,
        jane,
        day=date(2026, 11, 13),
        side="SELL",
        iid=iid,
        qty=D(100),
        price=D(200),
        commission=D(0),
        charges=[],
        ref="x",
        now=minute(35),
    )
    manual.check(conn, minute(36))
    assert (
        trade(conn, tid)[0] == "CANCELLED"
        and trade(conn, tid)[2] == "the shares are no longer held"
    )


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [{"left": "price", "op": "=", "right": "5"}],
        [{"left": "5", "op": "<", "right": "6"}],
        [{"left": "price", "op": "<", "right": "nonsense"}],
        [{"left": "price", "op": "<", "right": "macd@nope"}],
        [{"left": "price", "op": "<", "right": "entry:abc"}],
        [{"left": "price", "op": "<"}],
    ],
)
def test_bad_conditions_are_refused(bad):
    with pytest.raises(manual.ManualError):
        manual.validate(bad)


def test_good_conditions_are_normalised():
    got = manual.validate(
        [
            {"left": " PRICE", "op": ">=", "right": "ema:20"},
            {"left": "macd@signal", "op": "<", "right": "MACD"},
            {"left": "price", "op": "<", "right": "entry"},
        ]
    )
    assert got[0] == {"left": "price", "op": ">=", "right": "ema:20"} and got[1]["right"] == "macd"


def test_the_telegram_question_says_which_rule_tripped():
    from algo.portal import telegram

    text = telegram._line(
        "PENDING",
        "AAA",
        "SELL",
        D(100),
        D(194),
        None,
        None,
        "PAPER",
        None,
        "manual exit: price 194.00 < prev_low 195.00",
    )
    assert (
        text
        == "Proposed: SELL 100 AAA near 194. Your manual exit: price 194.00 < prev_low 195.00. Approve or reject it below."
    )
    assert "Your" not in telegram._line(
        "PENDING", "AAA", "BUY", D(1), D(1), None, None, "PAPER", None, "entry: oversold"
    )
