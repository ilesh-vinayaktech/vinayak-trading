# ruff: noqa: E501
"""The daily paper runner with the rise-odds basket (rise_tilt, rule D) through the real reader, stored ranks and strategy. ENGINEERING_TEST_ONLY: synthetic prices and ranks."""

from datetime import date
from decimal import Decimal as D

import pytest

from algo.core.clock import SimClock
from algo.paper import book
from algo.paper.runner import run_day
from tests.integration.paper.test_runner import DAY, NOW, env, orders  # noqa: F401  (env is a fixture)
from tests.integration.test_trend_pullback_engine import DAYS
from tests.support.portal import add_user

pytestmark = pytest.mark.integration
FRIDAY_BEFORE, WEDNESDAY = (
    date(2025, 1, 10),
    date(2025, 1, 15),
)  # DAY is Thursday 2025-01-16: the ISO week before it, and an earlier session of its own week
RANKS = [99, 97, 96, 85] + [
    10
] * 16  # stocks 0-2 are in the top 5%, stock 3 is between 80 and 95, the rest are low


def put_ranks(conn, ids, day, ranks=RANKS):
    conn.execute(
        "INSERT INTO rise_odds_model (version, horizon, train_end, trained_at, n_rows, features, payload, sha256) VALUES ('h5-2024-01-01', 5, '2024-01-01', now(), 1, %s, %s, 'x') ON CONFLICT DO NOTHING",
        (["a"], b"x"),
    )
    for iid, p in zip(ids, ranks, strict=True):
        conn.execute(
            "INSERT INTO rise_odds (day, instrument_id, horizon, prob, pct, model_version, kind) VALUES (%s, %s, 5, 0.5, %s, 'h5-2024-01-01', 'rel')",
            (day, iid, p),
        )


def account(conn, cash="1000000"):
    uid = add_user(conn, SimClock(NOW), "TRADER", "tilt@example.com")
    book.create_account(
        conn,
        uid,
        strategy_id="rise_tilt",
        params={},
        initial_cash=D(cash),
        started_on=DAYS[250],
        now=NOW,
    )
    return uid


def test_on_a_decision_day_the_top_ranked_become_equal_weight_pending_buys(env):  # noqa: F811
    conn, ids, lake = env
    put_ranks(conn, ids, FRIDAY_BEFORE)
    put_ranks(
        conn, ids, DAY
    )  # the previous scored day is in the week before: today is the first scored session of its week
    uid = account(conn)
    out = run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    assert out.status == "PROPOSED"
    rows = orders(conn, uid)
    assert {r[0] for r in rows} == set(ids[:3]) and all(
        r[1] == "BUY" and r[5] == "PENDING" for r in rows
    )  # stock 3 (rank 85) is not bought: it is not held
    assert all(r[4] == "entry: rise-odds rank 95 or more" for r in rows)
    targets = [
        (D("0.333333333") * D(1_000_000) / px).to_integral_value(rounding="ROUND_DOWN")
        for *_, px, _r, _s, _e, _n in [
            (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in rows
        ]
    ]
    assert (
        all(r[2] <= t for r, t in zip(rows, targets, strict=True))
        and [r[2] for r in rows[:-1]] == targets[:-1]
    )  # equal weight; only the last buy is trimmed to the cash left after the 1% buffer the runner keeps on each buy
    assert D("0.95") * 1_000_000 <= sum(r[2] * r[3] for r in rows) <= 1_000_000
    detail = conn.execute(
        "SELECT strategy_id, detail FROM paper_run WHERE user_id=%s", (uid,)
    ).fetchone()
    assert detail[0] == "rise_tilt" and detail[1]["audit"]["entries"] == sorted(ids[:3])


def test_a_held_stock_that_fell_below_80_is_proposed_for_sale_and_one_still_ranked_85_is_kept(env):  # noqa: F811
    conn, ids, lake = env
    put_ranks(conn, ids, FRIDAY_BEFORE)
    put_ranks(conn, ids, DAY)
    uid = account(conn)
    for iid in (ids[3], ids[5]):  # held: rank 85 (stays) and rank 10 (leaves)
        book.record_fill(
            conn,
            uid,
            day=DAYS[260],
            side="BUY",
            iid=iid,
            qty=D(100),
            price=D(60),
            commission=D(0),
            charges=[],
            ref=f"seed{iid}",
            now=NOW,
        )
    out = run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    assert out.status == "PROPOSED", out.detail
    sells = [r for r in orders(conn, uid) if r[1] == "SELL"]
    assert [(r[0], r[2], r[4]) for r in sells if r[0] == ids[5]] == [
        (ids[5], D(100), "exit: rank_below_80")
    ]
    assert ids[3] not in {r[0] for r in sells}  # the 85 stays in the basket


def test_in_the_middle_of_a_week_nothing_changes(env):  # noqa: F811
    conn, ids, lake = env
    put_ranks(conn, ids, WEDNESDAY)  # an earlier scored session of the same ISO week
    put_ranks(conn, ids, DAY)
    uid = account(conn)
    out = run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    assert out.status == "NO_CHANGE" and orders(conn, uid) == []


def test_without_the_days_stored_ranks_the_run_is_an_explicit_error_not_a_guess(env):  # noqa: F811
    conn, ids, lake = env
    put_ranks(conn, ids, FRIDAY_BEFORE)  # the rise-odds job has not run for DAY yet
    uid = account(conn)
    out = run_day(conn, uid, day=DAY, now=NOW, lake_root=lake)
    assert (
        out.status == "ERROR"
        and "no rise odds scores" in out.detail["reason"]
        and orders(conn, uid) == []
    )
