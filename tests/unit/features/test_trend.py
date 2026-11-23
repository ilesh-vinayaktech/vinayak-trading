# ruff: noqa: E501
"""sma_gap against numbers worked out by hand, and its registry entry."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from algo.features import registry, trend
from algo.features._shared import SessionBar

DAYS = [date(2026, 1, 5) + timedelta(days=i) for i in range(8)]


def bars(closes, skip_day=None):
    return {
        d: SessionBar(
            d,
            D(str(c)),
            D(str(c)),
            D(str(c)),
            D(str(c)),
            D(1000),
            datetime(d.year, d.month, d.day, 13, tzinfo=UTC),
        )
        for d, c in zip(DAYS, closes, strict=False)
        if d != skip_day
    }


CLOSES = [100, 100, 100, 100, 110, 120, 90, 80]


def test_the_gap_is_the_fast_average_over_the_slow_average_minus_one():
    r = trend.sma_gap(2, 4)(DAYS, bars(CLOSES))
    assert sorted(r) == DAYS[3:]  # four closes are needed
    assert r[DAYS[3]][0] == D("0")  # 100 / 100 - 1
    assert r[DAYS[4]][0] == D(
        "0.024390243902"
    )  # mean(100, 110) = 105 over mean(100, 100, 100, 110) = 102.5, minus 1
    assert r[DAYS[5]][0] == D(
        "0.069767441860"
    )  # mean(110, 120) = 115 over mean(100, 100, 110, 120) = 107.5, minus 1


def test_a_falling_market_gives_a_negative_gap_and_a_missing_session_gives_no_value():
    r = trend.sma_gap(2, 4)(DAYS, bars(CLOSES))
    assert r[DAYS[7]][0] < 0 < r[DAYS[5]][0]  # death cross at the end, golden cross on the way up
    gap = trend.sma_gap(2, 4)(DAYS, bars(CLOSES, skip_day=DAYS[5]))
    assert (
        DAYS[5] not in gap and DAYS[6] not in gap and DAYS[7] not in gap
    )  # a window containing the gap day has no value, nothing is filled


def test_the_registry_entry_is_the_50_over_200_day_gap():
    d = registry.DEFINITIONS["dist_sma_50_200d"]
    assert (
        d.manifest["warmup_bars"] == 200
        and d.manifest["parameters"] == {"fast": 50, "slow": 200}
        and d.family == "price"
    )
