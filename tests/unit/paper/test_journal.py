# ruff: noqa: E501
"""The decision journal: filled orders paired first-in-first-out into closed trades with the reason given at entry and exit, and what each earned after costs."""

from datetime import date
from decimal import Decimal

from algo.paper import journal
from algo.paper.journal import Fill


def f(day, side, qty, price, fee="0", reason="r", iid=1, sym="AAA", odds=None):
    return Fill(
        iid, sym, date(2026, 1, day), side, Decimal(qty), Decimal(price), Decimal(fee), reason, odds
    )


def test_a_buy_then_a_sell_is_one_trade_with_net_pnl_return_and_days_held():
    t = journal.trades(
        [f(2, "BUY", 10, 100, "5", "breakout", odds=88.0), f(12, "SELL", 10, 110, "5", "stop hit")]
    )
    assert len(t) == 1
    x = t[0]
    assert (x.entry_reason, x.exit_reason, x.days, x.entry_odds_pct) == (
        "breakout",
        "stop hit",
        10,
        88.0,
    )
    assert x.pnl == Decimal(90)  # 100 gross - 10 fees
    assert x.return_pct == Decimal(9)  # 90 on a cost of 1000


def test_fifo_splits_a_sell_across_two_buys_and_fees_follow_the_shares():
    t = journal.trades(
        [f(2, "BUY", 10, 100, "10"), f(3, "BUY", 10, 120, "10"), f(10, "SELL", 15, 130, "15")]
    )
    assert [x.qty for x in t] == [Decimal(10), Decimal(5)]
    assert t[0].pnl == Decimal(
        300 - 10 - 10
    )  # 10 shares x 30, less the whole first buy fee and 10/15 of the sell fee
    assert t[1].pnl == Decimal(
        50 - 5 - 5
    )  # 5 shares x 10, less half the second buy fee and 5/15 of the sell fee


def test_a_stock_still_held_is_not_a_closed_trade_and_stocks_do_not_mix():
    t = journal.trades(
        [
            f(2, "BUY", 10, 100),
            f(3, "BUY", 5, 50, iid=2, sym="BBB"),
            f(9, "SELL", 5, 60, iid=2, sym="BBB"),
        ]
    )
    assert [(x.symbol, x.qty) for x in t] == [("BBB", Decimal(5))]


def test_a_sell_with_nothing_bought_is_ignored_not_a_crash():
    assert journal.trades([f(2, "SELL", 5, 100)]) == []


def test_summary_counts_wins_and_averages_and_is_empty_safe():
    t = journal.trades(
        [
            f(2, "BUY", 10, 100),
            f(5, "SELL", 10, 110),
            f(6, "BUY", 10, 100, iid=2, sym="B"),
            f(9, "SELL", 10, 90, iid=2, sym="B"),
        ]
    )
    s = journal.summary(t)
    assert (
        s["trades"] == 2
        and s["wins"] == 1
        and s["win_rate_pct"] == 50.0
        and s["avg_return_pct"] == 0.0
        and s["avg_days"] == 3.0
    )
    assert journal.summary([]) == {
        "trades": 0,
        "wins": 0,
        "win_rate_pct": None,
        "avg_return_pct": None,
        "avg_days": None,
        "net_pnl": Decimal(0),
    }
