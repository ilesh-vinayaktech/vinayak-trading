# ruff: noqa: E501
"""ret_skip against numbers worked out by hand, and the registry entries that use it."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from algo.features import momentum, registry
from algo.features._shared import SessionBar

DAYS = [date(2026, 1, 5) + timedelta(days=i) for i in range(10)]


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


CLOSES = [100, 102, 101, 105, 107, 106, 110, 108, 112, 115]


def test_ret_skip_is_the_close_skip_sessions_back_over_the_close_n_back():
    r = momentum.ret_skip(6, 2)(DAYS, bars(CLOSES))
    assert sorted(r) == DAYS[6:]  # seven closes are needed
    assert r[DAYS[6]][0] == D("0.07")  # close[4]=107 / close[0]=100 - 1


def test_ret_skip_value_at_the_last_day():
    r = momentum.ret_skip(6, 2)(DAYS, bars(CLOSES))
    assert r[DAYS[9]][0] == D("0.028571428571")  # close[9-2]=108 / close[9-6]=105 - 1


def test_a_missing_session_in_the_window_gives_no_value_and_the_latest_move_is_not_used():
    r = momentum.ret_skip(6, 2)(DAYS, bars(CLOSES, skip_day=DAYS[8]))
    assert DAYS[8] not in r and DAYS[9] not in r and DAYS[6] in r
    a = momentum.ret_skip(6, 2)(DAYS, bars(CLOSES[:9] + [999]))
    assert a[DAYS[9]][0] == D("0.028571428571")  # a jump on the last day does not enter the value


def test_registry_has_the_momentum_and_100_day_features():
    d = registry.DEFINITIONS
    assert d["ret_252_21d"].manifest["warmup_bars"] == 253 and d["ret_252_21d"].module is momentum
    assert d["dist_sma_100d"].manifest["warmup_bars"] == 100 and d["dist_sma_100d"].manifest[
        "parameters"
    ] == {"n": 100}
