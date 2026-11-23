"""One stock's buy/sell decisions over a date range, on a synthetic series. ENGINEERING_TEST_ONLY: nothing here is a strategy
experiment and none of it may enter the validation registry."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal as D

import pytest

from algo.data.reader import AdjBar
from algo.strategies import hold_strong
from algo.strategies.signals import breakout_replay, replay, ride_replay
from algo.strategies.trend_pullback import TrendPullbackParams, _indicators
from algo.strategies.trend_ride import TrendRideParams

P = TrendPullbackParams()  # trend 200, buy below RSI 30, sell on a strong sell signal


def days(n, start=date(2025, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def bars(closes, opens=None):
    ds = days(len(closes))
    return ds, [
        AdjBar(
            datetime.combine(d, time(3, 45), UTC), (opens or closes)[i], c, c, c, D(1000), D(1), 1
        )
        for i, (d, c) in enumerate(zip(ds, closes, strict=True))
    ]


def rising(n, step="0.002"):
    p, out = D(100), []
    for _ in range(n):
        out.append(p)
        p *= 1 + D(step)
    return out


def dipped_then_recovered():
    """A long steady rise, a sharp 6-day drop that stays above the 200-day average, then a strong recovery."""
    out = rising(300)
    p = out[-1]
    for _ in range(6):
        p *= D("0.97")
        out.append(p)
    for _ in range(12):
        p *= D("1.03")
        out.append(p)
    return out


@pytest.fixture
def strength(monkeypatch):
    """hold_strong.read stubbed (it has its own tests): strong unless `firm` says otherwise, selling on the days in `sell`, cooling on the days in `cooling`."""

    def install(sell=(), cooling=(), firm=True):
        def read(window, cooldown=20, near_high=None):
            if len(window) < hold_strong.WARMUP:
                return None
            day = window[-1].ts.date()
            return hold_strong.Strength(D("0.3"), firm, day in sell, day in cooling)

        monkeypatch.setattr(hold_strong, "read", read)

    return install


def test_the_numbers_shown_are_the_ones_the_strategy_decides_on():
    closes = [c * (D(1) + D((i * 7) % 11) / 1000) for i, c in enumerate(rising(320))]
    ds, b = bars(closes)
    rows = replay(b, P, ds[0], ds[-1])
    for i in (hold_strong.WARMUP - 1, 280, 300, 319):
        want = _indicators(b[: i + 1], 200)
        got = next(r for r in rows if r.day == ds[i])
        assert want is not None and (got.close, got.sma, got.rsi) == want and got.ready
    assert not next(
        r for r in rows if r.day == ds[hold_strong.WARMUP - 2]
    ).ready  # one bar short of the strength rules' history


def test_a_dip_inside_a_strong_uptrend_is_bought_held_and_sold_only_on_a_strong_sell(strength):
    closes = dipped_then_recovered()
    opens = [c + 1 for c in closes]
    ds, b = bars(closes, opens)
    strength()
    buy = next(r for r in replay(b, P, ds[0], ds[-1]) if r.action == "BUY")
    sell_day = ds[ds.index(buy.day) + 5]
    strength(sell={sell_day})
    rows = replay(b, P, ds[0], ds[-1], holding=False)
    acts = [(r.day, r.action, r.reason) for r in rows if r.action]
    assert acts[:2] == [
        (buy.day, "BUY", "oversold in an uptrend"),
        (sell_day, "SELL", "strong_sell"),
    ]
    nxt = b[ds.index(buy.day) + 1]
    assert (buy.fill_day, buy.fill_price) == (ds[ds.index(buy.day) + 1], nxt.open)
    assert buy.holding_after is True and buy.rsi < P.entry_rsi and buy.close > buy.sma
    held = [r for r in rows if buy.day < r.day < sell_day]
    assert held and all(
        r.action is None and r.holding_after for r in held
    )  # the HOLD days: nothing to do, still in
    assert next(r for r in rows if r.day == sell_day).holding_after is False


def test_a_dip_in_a_weak_or_cooling_stock_is_not_bought(strength):
    ds, b = bars(dipped_then_recovered())
    strength(firm=False)
    assert all(r.action is None for r in replay(b, P, ds[0], ds[-1]))
    strength()
    day = next(r.day for r in replay(b, P, ds[0], ds[-1]) if r.action == "BUY")
    strength(cooling={r.day for r in replay(b, P, ds[0], ds[-1])})
    assert all(r.action is None for r in replay(b, P, ds[0], ds[-1]))
    assert day  # the same series does buy when it is strong and not cooling


def test_the_last_day_has_no_next_session_to_fill_on(strength):
    strength()
    full = dipped_then_recovered()
    ds, b = bars(full)
    buy_day = next(r.day for r in replay(b, P, ds[0], ds[-1]) if r.action == "BUY")
    closes = full[: ds.index(buy_day) + 1]  # the series ends on the day the BUY is decided
    ds, b = bars(closes)
    last = replay(b, P, ds[0], ds[-1])[-1]
    assert last.action == "BUY" and (last.fill_day, last.fill_price) == (None, None)


def test_a_holding_is_kept_until_a_strong_sell_and_one_already_held_is_not_bought_again(strength):
    closes = rising(300)
    p = closes[-1]
    for _ in range(80):
        p *= D("0.99")
        closes.append(p)
    ds, b = bars(closes)
    strength(sell={ds[330]})
    held = replay(b, P, ds[290], ds[-1], holding=True)
    sells = [r for r in held if r.action == "SELL"]
    assert [(r.day, r.reason, r.holding_after) for r in sells] == [(ds[330], "strong_sell", False)]
    assert all(r.action != "BUY" for r in held[: held.index(sells[0]) + 1])  # held: nothing to buy
    assert all(
        r.holding_after for r in held[: held.index(sells[0])]
    )  # RSI far above 60 and a falling price: still HOLD
    flat = replay(b, P, ds[290], ds[-1], holding=False)
    assert [
        r.action for r in flat if r.action
    ] != []  # not holding at the start: it may buy a dip first


def test_only_the_asked_days_are_returned_but_the_history_before_them_is_used():
    closes = dipped_then_recovered()
    ds, b = bars(closes)
    rows = replay(b, P, ds[310], ds[-1])
    assert rows[0].day == ds[310] and rows[-1].day == ds[-1] and all(r.ready for r in rows)
    assert replay(b, P, ds[-1] + timedelta(days=30), ds[-1] + timedelta(days=60)) == []
    short_ds, short = bars(rising(50))
    assert all(
        not r.ready and r.action is None for r in replay(short, P, short_ds[0], short_ds[-1])
    )


def test_the_strength_rules_not_the_trend_average_set_the_first_ready_day():
    ds, b = bars(rising(300))
    for p in (P, TrendPullbackParams(trend_sma=100)):
        first = next(r.day for r in replay(b, p, ds[0], ds[-1]) if r.ready)
        assert first == ds[hold_strong.WARMUP - 1]


def test_a_replay_that_ends_before_the_last_bar_stops_there():
    closes = dipped_then_recovered()
    ds, b = bars(closes)
    rows = replay(b, P, ds[300], ds[305])  # "To" a day in the middle of the history
    assert [r.day for r in rows] == ds[300:306]


def test_the_ride_replay_buys_a_fresh_high_in_a_strong_stock_and_sells_on_a_strong_sell(strength):
    ds, b = bars(rising(300))
    strength(sell={ds[290]})
    rows = ride_replay(b, TrendRideParams(), ds[270], ds[-1])
    acts = [(r.day, r.action, r.reason) for r in rows if r.action]
    assert acts[:2] == [
        (ds[270], "BUY", "fresh high in a strong uptrend"),
        (ds[290], "SELL", "strong_sell"),
    ]
    held = [r for r in rows if ds[270] < r.day < ds[290]]
    assert held and all(r.action is None and r.holding_after for r in held)  # HOLD days
    assert all(r.sma is None and r.rsi is None and r.ready for r in rows)
    start_held = ride_replay(b, TrendRideParams(), ds[270], ds[295], holding=True)
    assert [r.action for r in start_held if r.action][:1] == [
        "SELL"
    ]  # already in: nothing to buy first
    assert (rows[0].fill_day, rows[0].fill_price) == (ds[271], b[271].open)
    assert rows[-1].fill_day is None  # the last bar has no next session


def test_the_ride_replay_does_not_buy_weak_cooling_flat_or_unready_stocks(strength):
    ds, b = bars(rising(300))
    strength(firm=False)
    assert all(r.action is None for r in ride_replay(b, TrendRideParams(), ds[270], ds[-1]))
    strength(cooling=set(ds))
    assert all(r.action is None for r in ride_replay(b, TrendRideParams(), ds[270], ds[-1]))
    strength()
    ds, flat = bars([D(100)] * 300)  # never a fresh high
    assert all(r.action is None for r in ride_replay(flat, TrendRideParams(), ds[270], ds[-1]))
    short_ds, short = bars(rising(50))
    rows = ride_replay(short, TrendRideParams(), short_ds[0], short_ds[-1])
    assert rows and all(not r.ready and r.action is None for r in rows)
    assert (
        ride_replay(b, TrendRideParams(), ds[-1] + timedelta(days=30), ds[-1] + timedelta(days=60))
        == []
    )
    assert [r.day for r in ride_replay(b, TrendRideParams(), ds[270], ds[272])] == ds[
        270:273
    ]  # stops at `end`


def test_the_breakout_replay_buys_a_fresh_20_session_high_in_any_stock_and_sells_on_a_strong_sell(
    strength,
):
    ds, b = bars(
        [D(100) + D(i % 2) for i in range(299)] + [D(105)] + [D(105)] * 5
    )  # flat, then a jump above every earlier close, then flat
    strength(
        firm=False, sell={ds[303]}
    )  # not a strong stock: v2 would refuse it, the breakout does not
    rows = breakout_replay(b, ds[270], ds[-1])
    acts = [(r.day, r.action, r.reason) for r in rows if r.action]
    assert acts == [
        (ds[299], "BUY", "close above the highest close of the previous 20 sessions"),
        (ds[303], "SELL", "strong_sell"),
    ]
    assert (rows[299 - 270].fill_day, rows[299 - 270].fill_price) == (
        ds[300],
        b[300].open,
    ) and rows[-1].fill_day is None
    assert all(r.sma is None and r.rsi is None for r in rows)
    assert [r.action for r in breakout_replay(b, ds[270], ds[-1], holding=True) if r.action] == [
        "SELL"
    ]  # already in: nothing to buy first


def test_the_breakout_replay_does_not_buy_without_a_fresh_high_or_while_cooling(strength):
    ds, b = bars(
        rising(300)[:260] + [D(100)] * 40
    )  # a fall then flat: no close above the last 20 sessions' highest
    strength()
    assert all(r.action is None for r in breakout_replay(b, ds[270], ds[-1]))
    ds, b = bars([D(100) + D(i % 2) for i in range(299)] + [D(105)])
    strength(cooling=set(ds))
    assert all(r.action is None for r in breakout_replay(b, ds[270], ds[-1]))
