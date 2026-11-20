"""Trade summaries for the chart hover: each BUY paired with its SELL, 100 shares, costs and profit. ENGINEERING_TEST_ONLY: synthetic numbers."""

from datetime import date, timedelta
from decimal import Decimal as D

from algo.strategies.signals import SignalDay
from algo.strategies.trade_summary import summarize

D0 = date(2025, 1, 1)


def row(i, action=None, close="100", fill=None):
    nxt = D0 + timedelta(days=i + 1)
    return SignalDay(
        D0 + timedelta(days=i),
        D(close),
        None,
        None,
        True,
        action,
        "r" if action else None,
        False,
        nxt if fill else None,
        D(fill) if fill else None,
    )


def cost(day, side, qty, price):
    return qty * price * D("0.001")  # 0.1% a side, whatever the day


def test_a_closed_trade_is_attached_to_both_its_buy_and_its_sell_with_costs_and_profit():
    rows = [row(0, "BUY", fill="100"), row(1), row(2, "SELL", fill="110")]
    out = summarize(rows, cost)
    assert out[0] is out[2] and out[1] is None
    t = out[0]
    assert (t["status"], t["qty"], t["entry_price"], t["exit_price"], t["gross"]) == (
        "closed",
        100,
        "100.00",
        "110.00",
        "1000.00",
    )
    assert (
        t["entry_day"] == "2025-01-02" and t["exit_day"] == "2025-01-04"
    )  # the fills, next sessions after the decisions
    assert (t["charges"], t["slippage"], t["cost"], t["net"], t["return_pct"]) == (
        "21.00",
        "10.50",
        "31.50",
        "968.50",
        "9.69",
    )


def test_a_trade_still_open_is_marked_at_the_last_close_and_a_buy_on_the_last_bar_is_pending():
    t = summarize([row(0, "BUY", fill="100"), row(1, close="105"), row(2, close="120")], cost)[0]
    assert (t["status"], t["exit_price"], t["mark_day"], t["exit_day"], t["gross"]) == (
        "open",
        "120.00",
        "2025-01-03",
        None,
        "2000.00",
    )
    last = summarize([row(0, close="100"), row(1, "BUY", close="100")], cost)[1]
    assert last["status"] == "pending_entry" and last["entry_price"] is None and last["net"] is None
    sold_last = summarize([row(0, "BUY", fill="100"), row(1, "SELL", close="90")], cost)[1]
    assert (
        sold_last["status"] == "pending_exit"
        and sold_last["exit_price"] == "90.00"
        and sold_last["gross"] == "-1000.00"
    )


def test_a_losing_trade_has_a_negative_net_and_an_unknown_charge_schedule_leaves_the_costs_out():
    t = summarize([row(0, "BUY", fill="100"), row(1, "SELL", fill="95")], cost)[0]
    assert t["net"] == "-529.25" and t["return_pct"] == "-5.29"
    unknown = summarize([row(0, "BUY", fill="100"), row(1, "SELL", fill="95")], lambda *a: None)[0]
    assert (
        unknown["gross"] == "-500.00"
        and unknown["cost"] is None
        and unknown["net"] is None
        and unknown["slippage"] == "9.75"
    )


def test_a_sell_with_no_buy_before_it_and_a_second_buy_after_a_sell_are_handled():
    out = summarize(
        [
            row(0, "SELL", fill="100"),
            row(1, "BUY", fill="100"),
            row(2, "SELL", fill="101"),
            row(3, "BUY", fill="102"),
            row(4, close="103"),
        ],
        cost,
    )
    assert out[0] is None  # a replay that starts holding: no entry to price
    assert out[1] is out[2] and out[1]["status"] == "closed"
    assert out[3]["status"] == "open" and out[3] is not out[1]
