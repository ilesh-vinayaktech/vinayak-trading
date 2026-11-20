"""hold_strong rules on synthetic bars. ENGINEERING_TEST_ONLY: nothing here is a strategy experiment and none of it may enter the validation registry."""

from datetime import date
from decimal import Decimal as D

from algo.strategies import hold_strong as hs
from tests.unit.strategies.test_ema_macd_cross import bars_to
from tests.unit.strategies.test_nifty200_momentum import DAYS, LAST

N = len(DAYS)


def series(fn) -> dict[date, D]:
    return {d: D(str(round(fn(i), 4))) for i, d in enumerate(DAYS)}


def climb(i):  # +0.3% a day for the whole history: an uptrend at its high
    return 100 * 1.003**i


def chop(i):  # sideways with a little noise
    return 100 + (i % 2)


def crash(i):  # the climb, then a single 10% fall on the last day
    return climb(i) * (0.9 if i == N - 1 else 1)


def dip_and_recover(
    i,
):  # the climb, a 10% fall 6 sessions ago, then +3% a day back above the old high
    if i < N - 6:
        return climb(i)
    return climb(N - 7) * 0.9 * 1.03 ** (i - (N - 6))


def read(fn):
    return hs.read(bars_to(series(fn), LAST)[-300:])


def test_too_little_history_is_not_read():
    assert hs.read(bars_to(series(climb), DAYS[100])) is None


def test_a_steady_climb_is_firm_and_held_but_chop_is_neither():
    r = read(climb)
    assert r.firm and not r.sell and not r.cooling and r.ret > D("0.4")
    assert not read(chop).firm


def test_a_sharp_fall_is_a_strong_sell_and_starts_the_cooldown():
    r = read(crash)
    assert r.sell and r.cooling and not r.firm


def test_cooldown_outlasts_the_sell_signal():
    r = read(dip_and_recover)
    assert r.firm and r.cooling and not r.sell  # strong again, but not yet bought back


def test_the_cooldown_length_is_a_setting_and_todays_sell_always_counts():
    b = bars_to(series(dip_and_recover), LAST)[-300:]  # the sell signal was 6 sessions ago
    assert hs.read(b).cooling and hs.read(b, 10).cooling  # still inside 20 and 10 sessions
    assert (
        not hs.read(b, 3).cooling and not hs.read(b, 0).cooling
    )  # outside 3; 0 means only today's sell blocks
    assert (
        read(crash).cooling and hs.read(bars_to(series(crash), LAST)[-300:], 0).cooling
    )  # today's sell, any setting


def test_how_near_its_high_a_stock_must_be_is_a_setting():
    b = bars_to(series(dip_and_recover), LAST)[-300:]
    assert (
        hs.read(b).firm and hs.read(b, near_high=D("0.5")).firm
    )  # 98%+ of its high: firm at any threshold
    dip = bars_to(series(lambda i: climb(i) * (0.94 if i == N - 1 else 1)), LAST)[
        -300:
    ]  # 6% under the high, still above its EMA50
    assert hs.read(dip).firm and not hs.read(dip, near_high=D("0.97")).firm


def test_three_closes_under_the_ema_sell_while_the_stop_is_far_away():
    def whipsaw(
        i,
    ):  # big daily swings (ATR about 8%, stop far below), then 3 low closes in a row under the EMA50
        return 100 * 1.001**i * (0.96 if i % 2 == 0 or i >= N - 3 else 1.04)

    assert read(whipsaw).sell
    assert not read(
        lambda i: whipsaw(i) * (1.04 / 0.96 if i == N - 1 else 1)
    ).sell  # last close back up: no sell


def test_top_rs_keeps_the_best_fifth_and_shares_ranks_on_ties():
    rets = {i: D(i) for i in range(1, 11)}
    assert hs.top_rs(rets) == {8, 9, 10}  # percentile rank 0.8, 0.9, 1.0
    assert hs.top_rs({1: D(5), 2: D(5), 3: D(5)}) == set()  # all tied: average rank 0.67
