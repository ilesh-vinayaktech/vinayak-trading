"""A paper account running several saved strategies together: votes per stock, through the real reader and strategies. ENGINEERING_TEST_ONLY: synthetic prices."""

from decimal import Decimal as D

import pytest

from algo.paper import book, configs
from algo.paper.runner import run_day
from tests.integration.paper.test_runner import DAY, NOW, PARAMS, UP, env, orders, user  # noqa: F401  (env is a fixture)
from tests.integration.test_trend_pullback_engine import DAYS

pytestmark = pytest.mark.integration
BIGGER = {**PARAMS, "max_positions": 5}  # wants a fifth of the account per stock instead of a tenth


def save(conn, uid, name, params=PARAMS):
    return configs.create(
        conn,
        uid,
        name=name,
        universe="nifty200",
        max_instruments=None,
        timeframe="1D",
        params=params,
        now=NOW,
    )


def test_every_buyer_is_counted_for_each_stock_and_the_buys_say_how_many(env):  # noqa: F811
    conn, ids, lake = env
    uid = user(conn)
    a, b, c = save(conn, uid, "A"), save(conn, uid, "B"), save(conn, uid, "C", BIGGER)
    configs.use_many(conn, uid, [a, b, c])
    out = run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    assert out.status == "PROPOSED"
    rows = orders(conn, uid)
    assert rows and all(r[1] == "BUY" and r[5] == "PENDING" for r in rows)
    assert {r[0] for r in rows} <= set(ids[:UP])
    assert all(r[4] == "3 of 3 strategies say buy: A, B, C" for r in rows)
    for _, _, qty, px, *_ in rows:  # the buyers want 0.1, 0.1 and 0.2: the average
        assert qty == ((D("0.4") / 3) * D(1_000_000) / px).to_integral_value(rounding="ROUND_DOWN")
    run = conn.execute(
        "SELECT strategy_id, detail FROM paper_run WHERE user_id=%s", (uid,)
    ).fetchone()
    assert run[0] == "multi" and run[1]["universe"] == {"strategies": ["A", "B", "C"]}
    assert set(run[1]["audit"]["buy_votes"]) == {str(r[0]) for r in rows}


def test_a_holding_every_strategy_would_drop_is_proposed_for_sale_with_the_count(env):  # noqa: F811
    conn, ids, lake = env
    uid = user(conn)
    weak = ids[UP]  # a falling name: below its 200-day average, so each strategy lets it go
    book.record_fill(
        conn,
        uid,
        day=DAYS[260],
        side="BUY",
        iid=weak,
        qty=D(100),
        price=D(60),
        commission=D(0),
        charges=[],
        ref="seed",
        now=NOW,
    )
    configs.use_many(conn, uid, [save(conn, uid, "A"), save(conn, uid, "B")])
    run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    sells = [r for r in orders(conn, uid) if r[1] == "SELL"]
    assert [(r[0], r[2], r[4]) for r in sells] == [
        (weak, D(100), "2 of 2 strategies say sell: A, B")
    ]


def test_strategies_that_all_keep_their_targets_propose_nothing(env, monkeypatch):  # noqa: F811
    from algo.paper import runner
    from algo.strategies.trend_pullback import TrendPullback, TrendPullbackParams

    class Keeps(TrendPullback):
        def on_schedule(self, ctx):
            return None

    monkeypatch.setitem(runner.STRATEGIES, "trend_pullback", (Keeps, TrendPullbackParams))
    conn, _, lake = env
    uid = user(conn)
    configs.use_many(conn, uid, [save(conn, uid, "A"), save(conn, uid, "B")])
    out = run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    assert out.status == "NO_CHANGE" and orders(conn, uid) == []


def test_a_strategy_that_is_switched_off_holds_the_whole_run_back(env):  # noqa: F811
    from algo.risk import store

    conn, _, lake = env
    uid = user(conn)
    configs.use_many(conn, uid, [save(conn, uid, "A"), save(conn, uid, "B")])
    store.change(conn, "pause", "trend_pullback", by="jane", reason="looking", now=NOW)
    out = run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    assert out.status == "SKIPPED" and out.detail["reason"] == "the kill switch is PAUSE"


def test_choosing_several_strategies_marks_them_all_in_use_and_choosing_one_goes_back_to_single(
    env,  # noqa: F811
):
    conn, _, _ = env
    uid = user(conn)
    a, b, c = save(conn, uid, "A"), save(conn, uid, "B"), save(conn, uid, "C")
    configs.use_many(conn, uid, [b, a, a])  # the first is the primary; a repeat counts once
    used = {x["name"] for x in configs.list_for(conn, uid) if x["in_use"]}
    assert used == {"A", "B"}
    assert [v["name"] for v in configs.selected(conn, uid)] == ["A", "B"]
    with pytest.raises(configs.ConfigError, match="running this strategy"):
        configs.set_hidden(conn, uid, a, True)
    configs.use(conn, uid, c)  # one strategy again: the selection is cleared
    assert configs.selected(conn, uid) == []
    assert {x["name"] for x in configs.list_for(conn, uid) if x["in_use"]} == {"C"}
    configs.use_many(conn, uid, [a])  # a single choice is just `use`
    assert configs.selected(conn, uid) == []


def test_the_choice_is_checked_before_anything_changes(env):  # noqa: F811
    conn, _, _ = env
    uid = user(conn)
    a, b = save(conn, uid, "A"), save(conn, uid, "B")
    configs.set_hidden(conn, uid, b, True)
    with pytest.raises(configs.ConfigError, match="at least one"):
        configs.use_many(conn, uid, [])
    with pytest.raises(configs.ConfigError, match="hidden"):
        configs.use_many(conn, uid, [a, b])
    with pytest.raises(configs.ConfigError, match="one strategy"):
        configs.use_many(conn, uid, [a, save(conn, uid, "C")], "LIVE")
    assert configs.selected(conn, uid) == []
    assert not any(x["in_use"] for x in configs.list_for(conn, uid))


def test_a_strategy_another_login_runs_is_not_ticked_for_you_but_still_cannot_be_hidden(env):  # noqa: F811
    from algo.core.clock import SimClock
    from tests.support.portal import add_user

    conn, _, _ = env
    jane = user(conn)
    bob = add_user(conn, SimClock(NOW), "TRADER", "bob@example.com")
    book.create_account(
        conn,
        bob,
        strategy_id="trend_pullback",
        params={},
        initial_cash=D(1000),
        started_on=DAYS[250],
        now=NOW,
    )
    a, b = save(conn, jane, "A"), save(conn, jane, "B")
    configs.use_many(conn, jane, [a, b])
    assert {x["name"] for x in configs.list_for(conn, jane) if x["in_use"]} == {"A", "B"}
    assert not any(
        x["in_use"] for x in configs.list_for(conn, bob)
    )  # shared strategies, but not bob's account
    configs.use(conn, bob, b)
    assert {x["name"] for x in configs.list_for(conn, bob) if x["in_use"]} == {"B"}
    configs.use_many(
        conn, jane, [a]
    )  # jane unticks B: it is no longer ticked for her, though bob still runs it
    assert {x["name"] for x in configs.list_for(conn, jane) if x["in_use"]} == {"A"}
    with pytest.raises(configs.ConfigError, match="running this strategy"):
        configs.set_hidden(conn, jane, b, True)
