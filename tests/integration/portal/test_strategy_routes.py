from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from algo.paper import book
from tests.integration.portal.test_paper_routes import (  # noqa: F401  (env is a fixture)
    accounts,
    audit_actions,
    env,
    trader,
)
from tests.support.portal import add_user, sign_in

pytestmark = pytest.mark.integration
BODY = {
    "name": "Cautious",
    "universe": "nifty100",
    "max_instruments": 50,
    "timeframe": "1D",
    "params": {"entry_rsi": 30},
}
FULL = {"trend_sma": 200, "entry_rsi": 30, "near_high": 90, "cooldown": 20, "max_positions": 10}


def test_only_people_who_may_trade_can_use_the_strategy_routes(env):  # noqa: F811
    conn, app, clock, _ = env
    add_user(conn, clock, "VIEWER", "viewer@example.com")
    add_user(conn, clock, "TRADER", "jane@example.com")
    viewer = sign_in(app, "viewer@example.com")
    cid = uuid4()
    routes = [
        ("GET", "/api/strategies"),
        ("GET", f"/api/strategies/{cid}/signals"),
        ("POST", "/api/strategies"),
        ("POST", f"/api/strategies/{cid}"),
        ("POST", f"/api/strategies/{cid}/use"),
        ("POST", f"/api/strategies/{cid}/delete"),
        ("GET", f"/api/strategies/{cid}/stage"),
        ("POST", f"/api/strategies/{cid}/stage"),
    ]
    for method, path in routes:
        body = {} if method == "POST" else None
        assert viewer.request(method, path, json=body).status_code == 403, path
        assert TestClient(app).request(method, path, json=body).status_code == 401, path


def test_a_strategy_is_created_listed_changed_and_deleted_with_every_step_audited(env):  # noqa: F811
    conn, app, clock, _ = env
    _, c = trader(conn, app, clock)
    first = c.get("/api/strategies").json()
    assert first["strategies"] == [] and first["label"] == "UNVALIDATED"
    assert [u["key"] for u in first["options"]["universes"]][0] == "nifty50"
    cid = c.post("/api/strategies", json=BODY).json()["config_id"]
    listed = c.get("/api/strategies").json()["strategies"]
    assert len(listed) == 1 and listed[0]["config_id"] == cid and listed[0]["in_use"] is False
    assert listed[0]["params"] == FULL
    assert listed[0]["created_at"].startswith("2026-11-11T10:00:00")
    changed = {**BODY, "name": "Bolder", "max_instruments": None, "params": {"entry_rsi": 20}}
    assert c.post(f"/api/strategies/{cid}", json=changed).json() == {"ok": True}
    got = c.get("/api/strategies").json()["strategies"][0]
    assert (got["name"], got["max_instruments"], got["params"]["entry_rsi"]) == ("Bolder", None, 20)
    assert c.post(f"/api/strategies/{cid}/delete", json={}).json() == {"ok": True}
    assert c.get("/api/strategies").json()["strategies"] == []
    assert audit_actions(conn, "strategy.%") == [
        "strategy.created",
        "strategy.changed",
        "strategy.deleted",
    ]


def test_bad_settings_names_and_other_peoples_ids_are_refused_and_change_nothing(env):  # noqa: F811
    conn, app, clock, _ = env
    _, c = trader(conn, app, clock)
    _, c2 = trader(conn, app, clock, "bob@example.com")
    cid = c.post("/api/strategies", json=BODY).json()["config_id"]
    assert c.post("/api/strategies", json=BODY).status_code == 400  # name taken
    for bad in (
        {**BODY, "name": "B1", "universe": "x"},
        {**BODY, "name": "B2", "timeframe": "1h"},
        {**BODY, "name": "B3", "params": {"entry_rsi": 99}},
        {**BODY, "name": "  "},
    ):
        assert c.post("/api/strategies", json=bad).status_code == 400
    assert (
        c.post("/api/strategies", json={**BODY, "name": "B4", "max_instruments": 3}).status_code
        == 422
    )
    assert c2.post(f"/api/strategies/{cid}", json=BODY).status_code == 404
    assert c2.post(f"/api/strategies/{cid}/use", json={}).status_code == 404
    assert c2.post(f"/api/strategies/{cid}/delete", json={}).status_code == 404
    assert len(c.get("/api/strategies").json()["strategies"]) == 1
    assert audit_actions(conn, "strategy.%") == ["strategy.created"]


def test_a_trend_ride_strategy_can_be_saved_replayed_used_on_paper_and_keeps_its_kind(env):  # noqa: F811
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    ride = {
        **BODY,
        "name": "Ride",
        "strategy_id": "trend_ride",
        "params": {"breakout": 55, "cooldown": 10, "near_high": 70},
    }
    cid = c.post("/api/strategies", json=ride).json()["config_id"]
    mine = next(s for s in c.get("/api/strategies").json()["strategies"] if s["config_id"] == cid)
    assert mine["strategy_id"] == "trend_ride"
    assert mine["params"] == {
        "breakout": 55,
        "near_high": 70,
        "cooldown": 10,
        "max_positions": 10,
    }  # the unset ones take their defaults
    assert c.get("/api/strategies").json()["options"]["ride_params"]["breakout"] == [20, 55]
    for bad in (
        {"breakout": 30},
        {"trend_sma": 200},
        {"near_high": 95},
    ):  # another kind's setting, or not allowed
        assert (
            c.post("/api/strategies", json={**ride, "name": "Bad", "params": bad}).status_code
            == 400
        )
    days = _series(conn, ids["BBB"])
    q = {"instrument_id": ids["BBB"], "start": days[255].isoformat(), "end": days[-1].isoformat()}
    d = c.get(f"/api/strategies/{cid}/signals", params=q).json()
    assert (
        d["strategy"] == "Ride" and d["params"]["breakout"] == 55 and "HOLD" in " ".join(d["notes"])
    )
    assert c.post(f"/api/strategies/{cid}", json={**ride, "params": {"cooldown": 0}}).json() == {
        "ok": True
    }
    assert (
        c.post(
            f"/api/strategies/{cid}", json={**ride, "strategy_id": "trend_pullback", "params": {}}
        ).status_code
        == 400
    )
    accounts(conn, uid)
    assert c.post(f"/api/strategies/{cid}/use", json={}).json() == {"ok": True}
    a = c.get("/api/paper/account").json()["account"]
    assert (
        a["strategy_id"] == "trend_ride"
        and a["params"]["cooldown"] == 0
        and a["params"]["breakout"] == 20
    )
    r = c.post("/api/paper/account/settings", json={"params": {"near_high": 60}})
    assert r.status_code == 200, (
        r.text
    )  # a trend ride account's settings are checked as trend ride settings
    assert c.get("/api/paper/account").json()["account"]["params"]["near_high"] == 60


def test_the_paper_account_picks_a_strategy_and_follows_its_edits(env):  # noqa: F811
    conn, app, clock, _ = env
    uid, c = trader(conn, app, clock)
    cid = c.post("/api/strategies", json=BODY).json()["config_id"]
    assert c.post(f"/api/strategies/{cid}/use", json={}).status_code == 400  # no account yet
    accounts(conn, uid)
    assert c.post(f"/api/strategies/{cid}/use", json={}).json() == {"ok": True}
    a = c.get("/api/paper/account").json()["account"]
    assert (a["universe"], a["max_instruments"], a["params"]["entry_rsi"]) == ("nifty100", 50, 30)
    assert c.get("/api/strategies").json()["strategies"][0]["in_use"] is True
    assert c.post(f"/api/strategies/{cid}/delete", json={}).status_code == 400  # in use
    assert c.post(f"/api/strategies/{cid}", json={**BODY, "universe": "nifty50"}).json() == {
        "ok": True
    }
    assert book.get_account(conn, uid)["universe"] == "nifty50"
    assert audit_actions(conn, "strategy.%") == [
        "strategy.created",
        "strategy.used",
        "strategy.changed",
    ]


def _series(conn, iid):
    """A long rise, a 4-day dip that stays inside 10% of the high, a recovery, then a 6-day collapse (about 320 sessions)."""
    from datetime import date, timedelta
    from decimal import Decimal as D

    from tests.support.bt import put_bars

    day, price, out = date(2025, 1, 1), D(100), {}
    steps = [D("1.004")] * 300 + [D("0.985")] * 4 + [D("1.004")] * 10 + [D("0.93")] * 6
    for step in steps:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        out[day] = price
        price *= step
        day += timedelta(days=1)
    put_bars(conn, iid, out, spread=D("0.015"))
    return sorted(out)


def test_the_signals_replay_one_stocks_decisions_from_a_chosen_day(env):  # noqa: F811
    conn, app, clock, ids = env
    _, c = trader(conn, app, clock)
    cid = c.post("/api/strategies", json=BODY).json()["config_id"]
    days = _series(conn, ids["BBB"])
    q = {"instrument_id": ids["BBB"], "start": days[0].isoformat(), "end": days[-1].isoformat()}
    r = c.get(f"/api/strategies/{cid}/signals", params={**q, "start": days[250].isoformat()})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["strategy"] == "Cautious" and d["label"] == "UNVALIDATED"
    assert d["params"]["entry_rsi"] == 30 and "how many stocks are held" in " ".join(d["notes"])
    assert (
        d["days"][0]["day"] == days[250].isoformat()
        and d["days"][-1]["day"] == days[-1].isoformat()
    )
    actions = [(x["action"], x["reason"]) for x in d["days"] if x["action"]]
    assert actions[0] == ("BUY", "oversold in an uptrend") and d["summary"] == {
        "buys": 1,
        "sells": 1,
    }
    buy = next(x for x in d["days"] if x["action"] == "BUY")
    assert buy["fill_day"] > buy["day"] and isinstance(buy["fill_price"], str)
    assert all(isinstance(x["close"], str) for x in d["days"])
    held = c.get(
        f"/api/strategies/{cid}/signals",
        params={**q, "start": days[250].isoformat(), "holding": "true"},
    ).json()
    assert held["days"][0]["holding_after"] is True or held["days"][0]["action"] == "SELL"


def test_the_built_in_strategies_replay_a_stock_without_a_saved_strategy(env):  # noqa: F811
    conn, app, clock, ids = env
    _, c = trader(conn, app, clock)
    days = _series(conn, ids["BBB"])
    q = {"instrument_id": ids["BBB"], "start": days[255].isoformat(), "end": days[-1].isoformat()}
    pull = c.get("/api/strategies/builtin/trend_pullback/signals", params=q)
    assert pull.status_code == 200, pull.text
    p = pull.json()
    assert p["strategy"] == "Trend pullback v2" and p["label"] == "UNVALIDATED"
    assert p["params"] == {
        "trend_sma": 200,
        "entry_rsi": 30,
        "near_high": 90,
        "cooldown": 20,
        "max_positions": 10,
    }
    assert p["summary"]["buys"] >= 1 and "HOLD" in " ".join(p["notes"])
    ride = c.get("/api/strategies/builtin/trend_ride/signals", params=q).json()
    assert ride["strategy"] == "Trend ride v2" and ride["params"] == {
        "breakout": 20,
        "near_high": 90,
        "cooldown": 20,
        "max_positions": 10,
    }
    short = c.get("/api/strategies/builtin/trend_ride/signals", params={**q, "cooldown": 0}).json()
    assert (
        short["params"]["cooldown"] == 0 and short["summary"]["buys"] >= ride["summary"]["buys"]
    )  # shorter never buys less
    assert (
        c.get("/api/strategies/builtin/trend_ride/signals", params={**q, "cooldown": 7}).status_code
        == 422
    )
    acts = [(x["action"], x["reason"]) for x in ride["days"] if x["action"]]
    assert acts[0] == ("BUY", "fresh high in a strong uptrend") and ("SELL", "strong_sell") in acts
    assert all(x["sma"] is None and x["rsi"] is None for x in ride["days"])
    # every BUY and SELL carries the 100-share round trip for the hover: entry, exit, costs and profit; the other days carry none
    marked = [x for x in ride["days"] if x["action"]]
    assert marked and all(x["trade"] is not None and x["trade"]["qty"] == 100 for x in marked)
    assert all(x["trade"] is None for x in ride["days"] if not x["action"])
    closed = next(
        x["trade"] for x in marked if x["action"] == "SELL" and x["trade"]["status"] == "closed"
    )
    assert closed["entry_price"] and closed["exit_price"] and closed["gross"] is not None
    assert (
        "cost" in closed and "net" in closed
    )  # null when no stored cost schedule covers the day (the test database has none); the unit tests cover the sums
    pair = [x for x in marked if x["trade"] == closed]
    assert [x["action"] for x in pair] == [
        "BUY",
        "SELL",
    ]  # the same summary on both ends of the trade
    assert c.get("/api/strategies/builtin/nope/signals", params=q).status_code == 404
    assert (
        c.get(
            "/api/strategies/builtin/trend_ride/signals",
            params={**q, "start": q["end"], "end": q["start"]},
        ).status_code
        == 422
    )
    assert (
        c.get(
            "/api/strategies/builtin/trend_ride/signals", params={**q, "instrument_id": 999999}
        ).status_code
        == 404
    )
    assert (
        c.get(
            "/api/strategies/builtin/trend_ride/signals", params={**q, "start": "2000-01-01"}
        ).status_code
        == 422
    )  # over 10 years


def test_the_frozen_trend_strategies_are_shown_to_the_end_asked_with_the_holdout_note(env):  # noqa: F811
    conn, app, clock, ids = env
    _, c = trader(conn, app, clock)
    cid = c.post("/api/strategies", json=BODY).json()["config_id"]
    days = _series(conn, ids["BBB"])
    q = {"instrument_id": ids["BBB"], "start": days[250].isoformat(), "end": days[-1].isoformat()}
    d = c.get(f"/api/strategies/{cid}/signals", params=q).json()
    assert (
        d["days"][-1]["day"] == days[-1].isoformat()
    )  # no research-end cap on the trend strategies
    assert any("HOLD_STRONG_V1" in n and "did NOT meet" in n for n in d["notes"])
    ride = c.get("/api/strategies/builtin/trend_ride/signals", params=q).json()
    assert ride["days"][-1]["day"] == days[-1].isoformat() and any(
        "HOLD_STRONG_V1" in n for n in ride["notes"]
    )


def test_the_signals_refuse_other_peoples_strategies_unknown_stocks_and_bad_ranges(env):  # noqa: F811
    conn, app, clock, ids = env
    _, c = trader(conn, app, clock)
    _, c2 = trader(conn, app, clock, "bob@example.com")
    cid = c.post("/api/strategies", json=BODY).json()["config_id"]
    ok = {"instrument_id": ids["AAA"], "start": "2026-01-01", "end": "2026-02-01"}
    assert (
        c.get(f"/api/strategies/{cid}/signals", params=ok).status_code == 200
    )  # no bars before: nothing ready, still answers
    assert c2.get(f"/api/strategies/{cid}/signals", params=ok).status_code == 404
    assert c.get(f"/api/strategies/{uuid4()}/signals", params=ok).status_code == 404
    assert (
        c.get(f"/api/strategies/{cid}/signals", params={**ok, "instrument_id": 999999}).status_code
        == 404
    )
    assert (
        c.get(f"/api/strategies/{cid}/signals", params={**ok, "end": "2025-01-01"}).status_code
        == 422
    )
    assert (
        c.get(f"/api/strategies/{cid}/signals", params={**ok, "start": "1970-01-01"}).status_code
        == 422
    )


def test_a_strategy_moves_to_paper_with_a_reason_but_cannot_go_live_without_a_run_and_the_record_is_audited(
    env,  # noqa: F811
):
    conn, app, clock, _ = env
    _, c = trader(conn, app, clock)
    cid = c.post("/api/strategies", json=BODY).json()["config_id"]
    assert c.get("/api/strategies").json()["strategies"][0]["stage"] == "RESEARCH"
    assert (
        c.post(
            f"/api/strategies/{cid}/stage", json={"to_stage": "PAPER", "reason": " "}
        ).status_code
        == 400
    )
    assert c.post(
        f"/api/strategies/{cid}/stage", json={"to_stage": "PAPER", "reason": "prove the plumbing"}
    ).json() == {"stage": "PAPER"}
    live = c.post(f"/api/strategies/{cid}/stage", json={"to_stage": "LIVE", "reason": "go"})
    assert live.status_code == 400 and "needs a backtest run" in live.json()["detail"]
    got = c.get(f"/api/strategies/{cid}/stage").json()
    assert got["stage"] == "PAPER" and got["label"] == "UNVALIDATED"
    (h,) = got["history"]
    assert (h["from_stage"], h["to_stage"], h["reason"], h["at"][:10]) == (
        "RESEARCH",
        "PAPER",
        "prove the plumbing",
        "2026-11-11",
    )
    assert "unvalidated" in h["waived"][0]
    assert c.get("/api/strategies").json()["strategies"][0]["stage"] == "PAPER"
    assert audit_actions(conn, "strategy.stage%") == ["strategy.stage_changed"]


def test_another_persons_strategy_has_no_stage_to_read_or_move(env):  # noqa: F811
    conn, app, clock, _ = env
    _, jane = trader(conn, app, clock)
    cid = jane.post("/api/strategies", json=BODY).json()["config_id"]
    add_user(conn, clock, "TRADER", "other@example.com")
    other = sign_in(app, "other@example.com")
    assert other.get(f"/api/strategies/{cid}/stage").status_code == 404
    assert (
        other.post(
            f"/api/strategies/{cid}/stage", json={"to_stage": "PAPER", "reason": "r"}
        ).status_code
        == 404
    )
    assert jane.get(f"/api/strategies/{cid}/stage").json()["stage"] == "RESEARCH"
