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


def test_totals_count_buys_sells_and_add_up_the_priced_round_trips_once_each():
    from algo.strategies.trade_summary import rows_from_marks, totals

    s = [
        (D0 + timedelta(days=i), D(o), D(c))
        for i, (o, c) in enumerate(
            [(100, 100), (100, 101), (110, 110), (110, 111), (90, 90), (95, 95)]
        )
    ]
    rows = rows_from_marks(s, {s[0][0]: "BUY", s[2][0]: "SELL", s[3][0]: "BUY"})
    assert [r.fill_price for r in rows[:4]] == [
        D(100),
        None,
        D(110),
        D(90),
    ]  # next session's open; a mark's fill is the following day
    t = totals(rows, summarize(rows, cost))
    assert (t["buys"], t["sells"], t["closed"], t["open"], t["wins"], t["losses"]) == (
        2,
        1,
        1,
        1,
        1,
        0,
    )
    first, second = t["trades"]
    assert [(x["buy_day"], x["sell_day"]) for x in t["trades"]] == [
        (str(s[0][0]), str(s[2][0])),
        (str(s[3][0]), None),
    ]  # the days the strategy called them, to attach its reasons
    assert (
        first["status"] == "closed"
        and first["gross"] == "1000.00"
        and second["status"] == "open"
        and second["gross"] == "500.00"
    )  # open: bought 90, marked at the last close 95
    assert D(t["net"]) == D(first["net"]) + D(second["net"]) and D(t["gross"]) == D("1500.00")


def test_a_trade_with_no_cost_schedule_is_left_out_of_the_money_totals_and_a_last_bar_buy_is_pending():
    from algo.strategies.trade_summary import rows_from_marks, totals

    s = [(D0 + timedelta(days=i), D(100), D(100)) for i in range(3)]
    rows = rows_from_marks(s, {s[0][0]: "BUY", s[1][0]: "SELL", s[2][0]: "BUY"})
    t = totals(rows, summarize(rows, lambda *a: None))
    assert (t["unpriced"], t["pending_entry"], t["net"], t["cost"], t["gross"], t["closed"]) == (
        1,
        1,
        None,
        None,
        "0.00",
        1,
    )  # money totals are withheld, not shown as zero


def test_performance_follows_the_trade_day_by_day_and_sets_it_beside_buy_and_hold():
    from algo.strategies.trade_summary import performance, rows_from_marks, unique_trades

    closes = [100, 110, 120, 90, 100, 100]
    s = [
        (D0 + timedelta(days=i), D(c), D(c)) for i, c in enumerate(closes)
    ]  # open == close, so fills are easy to work out
    rows = rows_from_marks(
        s, {s[0][0]: "BUY", s[2][0]: "SELL"}
    )  # buys at day1's open 110, sells at day3's open 90
    p = performance(s, unique_trades(summarize(rows, lambda *a: D(0))), {s[0][0]: "BULL"})
    assert p["capital"] == "10000.00" and p["costs_included"] and p["sessions"] == 6
    st, bh = p["strategy"], p["buy_hold"]
    assert (
        st["total_return_pct"] == "-20.10"
    )  # 100 shares: day1 0 (bought at its open 110), day2 +1000, day3 the gap down to the 90 open -3000, minus 10 slippage
    assert st["cost_pct_of_capital"] == "0.10"
    assert (
        st["exposure_pct"] == "33.33" and st["trades_per_year"] is None and st["cagr_pct"] is None
    )  # held days 1-2 of 6; under a year: no CAGR
    assert bh["total_return_pct"] == "0.00" and bh["exposure_pct"] == "100.00"
    assert [(y["year"], y["trades"]) for y in p["by_year"]] == [(2025, 1)]
    assert p["by_regime"][0]["regime"] == "BULL" and p["by_regime"][1]["regime"] == "UNKNOWN"
    assert sum(r["sessions"] for r in p["by_regime"]) == 6


def test_performance_with_an_unpriced_trade_withholds_the_cost_and_a_short_series_has_none():
    from algo.strategies.trade_summary import performance, rows_from_marks, unique_trades

    s = [(D0 + timedelta(days=i), D(100), D(100)) for i in range(4)]
    rows = rows_from_marks(s, {s[0][0]: "BUY", s[1][0]: "SELL"})
    p = performance(s, unique_trades(summarize(rows, lambda *a: None)), {})
    assert p["costs_included"] is False and p["strategy"]["cost_pct_of_capital"] is None
    assert performance(s[:1], [], {}) is None
