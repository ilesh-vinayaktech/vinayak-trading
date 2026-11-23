"""What approving one order does to the account: its size, the risk if the stop is hit, the cost, and how concentrated the account becomes, with a plain warning for each limit crossed."""

from decimal import Decimal as D

import pytest

from algo.paper import order_impact as oi

PROFILE = {
    "price": 100.0,
    "atr": 2.0,
    "atr_pct": 2.0,
    "stop_distance": 4.0,
    "stop_price": 96.0,
    "adv_value": 5e8,
}


def run(
    side="BUY",
    qty=100,
    price=100,
    profile=PROFILE,
    rt=0.4,
    equity=1_000_000,
    cash=500_000,
    values=None,
    symbol="AAA",
    industry="Banks",
    industry_of=None,
):
    values = {"BBB": D(100_000)} if values is None else values
    return oi.impact(
        side=side, qty=D(qty), price=D(price), profile=profile, round_trip_pct=rt, equity=D(equity), cash=D(cash),
        values=values, symbol=symbol, industry=industry, industry_of=industry_of or {"BBB": "Banks"},
    )  # fmt: skip


def test_a_buy_shows_its_size_the_loss_if_the_stop_is_hit_and_the_cost():
    out = run()  # Rs 10,000 of a Rs 10 lakh account, stop 4 below
    assert out["value"] == pytest.approx(10_000) and out["pct_of_equity"] == pytest.approx(1.0)
    assert (
        out["stop_price"] == pytest.approx(96.0)
        and out["risk_if_stopped"] == pytest.approx(400.0)
        and out["risk_pct_of_equity"] == pytest.approx(0.04)
    )
    assert (
        out["round_trip_pct"] == 0.4
        and out["cost_vs_atr"] == pytest.approx(0.2)
        and out["share_of_adv_pct"] == pytest.approx(0.002)
    )
    assert out["warnings"] == []


def test_the_stock_and_its_industry_weights_before_and_after_count_what_is_already_held():
    out = run(
        values={"AAA": D(50_000), "BBB": D(100_000), "CCC": D(60_000)},
        industry_of={"AAA": "Banks", "BBB": "Banks", "CCC": "IT"},
    )
    assert (out["stock_pct_before"], out["stock_pct_after"]) == (
        pytest.approx(5.0),
        pytest.approx(6.0),
    )
    assert (out["industry"], out["industry_pct_before"], out["industry_pct_after"]) == (
        "Banks",
        pytest.approx(15.0),
        pytest.approx(16.0),
    )
    assert out["cash_pct_after"] == pytest.approx(49.0)


def test_each_limit_crossed_gives_its_own_plain_warning():
    big = run(
        qty=2500, values={"BBB": D(100_000)}
    )  # Rs 2.5 lakh: 25% of the account, in Banks with BBB: 35%; stop loss 10,000 = 1%
    assert any("AAA would be 25.0% of the account" in w for w in big["warnings"])
    assert any("Banks would be 35.0% of the account" in w for w in big["warnings"])
    risky = run(
        qty=1500, profile={**PROFILE, "stop_distance": 20.0, "stop_price": 80.0}
    )  # 1500 x 20 = Rs 30,000 = 3% of the account
    assert any("lose 3.0% of the account" in w for w in risky["warnings"])
    costly = run(rt=0.8)  # 0.8% to get in and out is 40% of a normal day's move
    assert any("cost" in w.lower() and "40%" in w for w in costly["warnings"])
    thin = run(profile={**PROFILE, "adv_value": 100_000.0})  # the order is the whole day's trading
    assert any("traded value" in w for w in thin["warnings"])
    broke = run(cash=5_000)
    assert any("cash" in w.lower() for w in broke["warnings"])


def test_a_sell_has_no_stop_and_no_concentration_warning_and_reduces_the_weights():
    out = run(
        side="SELL",
        qty=100,
        values={"AAA": D(50_000), "BBB": D(100_000)},
        industry_of={"AAA": "Banks", "BBB": "Banks"},
    )
    assert (
        out["stop_price"] is None
        and out["risk_if_stopped"] is None
        and out["risk_pct_of_equity"] is None
    )
    assert (out["stock_pct_after"], out["industry_pct_after"]) == (
        pytest.approx(4.0),
        pytest.approx(14.0),
    )
    assert out["cash_pct_after"] == pytest.approx(51.0) and out["warnings"] == []


def test_missing_pieces_are_none_not_guesses_and_a_zero_account_does_not_divide_by_zero():
    out = run(profile=None, rt=None)
    assert (
        out["risk_if_stopped"] is None
        and out["round_trip_pct"] is None
        and out["cost_vs_atr"] is None
        and out["share_of_adv_pct"] is None
    )
    zero = run(equity=0, cash=0, values={})
    assert zero["pct_of_equity"] is None and zero["stock_pct_after"] is None
    nowhere = run(industry=None)
    assert nowhere["industry"] is None and nowhere["industry_pct_after"] is None
