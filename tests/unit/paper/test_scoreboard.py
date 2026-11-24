from datetime import date, timedelta
from decimal import Decimal as D

from algo.paper.scoreboard import MIN_DAYS, MIN_TRADES, build

START = date(2026, 1, 1)


def days(n, f):
    return [(START + timedelta(days=i), D(f(i))) for i in range(n)]


def test_a_young_account_is_too_early_whatever_it_earned():
    r = build(
        initial_cash=D(100),
        started_on=START,
        curve=days(5, lambda i: 110),
        bench=days(5, lambda i: 1000),
        trades=3,
        wins=3,
    )
    assert (
        r["verdict"] == "too_early"
        and r["return_pct"] == 10
        and r["excess_pct"] == 10
        and "5 of 60" in r["note"]
    )


def test_enough_days_and_trades_read_ahead_or_behind_the_market_over_the_same_days():
    bench = days(MIN_DAYS, lambda i: 1000 + 5 * i)  # +5.9% over the window
    up = build(
        initial_cash=D(100),
        started_on=START,
        curve=days(MIN_DAYS, lambda i: 100 + i),
        bench=bench,
        trades=MIN_TRADES,
        wins=20,
    )
    assert (
        up["verdict"] == "ahead"
        and up["benchmark_pct"] == (1000 + 5 * (MIN_DAYS - 1)) / 10 - 100
        and round(up["win_rate_pct"], 1) == 66.7
    )
    down = build(
        initial_cash=D(100),
        started_on=START,
        curve=days(MIN_DAYS, lambda i: 100),
        bench=bench,
        trades=MIN_TRADES,
        wins=0,
    )
    assert down["verdict"] == "behind"


def test_no_equity_yet_or_no_benchmark_gives_no_excess_and_never_a_verdict():
    assert (
        build(initial_cash=D(100), started_on=START, curve=[], bench=[], trades=0, wins=0)[
            "verdict"
        ]
        == "too_early"
    )
    r = build(
        initial_cash=D(100),
        started_on=START,
        curve=days(MIN_DAYS, lambda i: 120),
        bench=[],
        trades=MIN_TRADES,
        wins=1,
    )
    assert r["excess_pct"] is None and r["verdict"] == "too_early"


def test_random_baskets_give_a_fixed_band_and_the_share_beaten_and_nothing_from_a_tiny_pool():
    from algo.paper.scoreboard import random_baskets

    pool = [float(i) for i in range(-20, 40)]  # 60 stocks from -20% to +39%
    a = random_baskets(pool, 100.0)
    assert a == random_baskets(pool, 100.0)  # same seed, same answer
    assert (
        a["beat_pct"] == 100.0
        and a["p10_pct"] < a["median_pct"] < a["p90_pct"]
        and 5 < a["median_pct"] < 15
    )
    assert random_baskets(pool, -100.0)["beat_pct"] == 0.0
    assert random_baskets([1.0] * 29, 5.0) is None
