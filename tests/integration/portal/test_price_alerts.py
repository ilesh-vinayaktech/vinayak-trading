# ruff: noqa: E501, F811
"""Price alerts: the owner writes rules on a stock; when one holds during the session the alert fires once, is told to that person only, and no order is ever made."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.paper import jobs
from algo.portal import price_alerts, telegram
from tests.integration.paper.test_manual import (  # noqa: F401  (env is a fixture)
    T0,
    add_user,
    env,
    minute,
    quote,
)
from tests.support.portal import add_user as portal_user
from tests.support.portal import make_app, settings, sign_in

pytestmark = pytest.mark.integration
BELOW = [{"left": "price", "op": "<", "right": "prev_low"}]  # the last session's low is 195


def status(conn, aid):
    return conn.execute(
        "SELECT status, trigger_detail, triggered_at FROM price_alert WHERE alert_id=%s", (aid,)
    ).fetchone()


def test_an_alert_fires_once_when_its_rule_holds_and_never_makes_an_order(env):
    conn, jane, iid = env
    aid = price_alerts.create(conn, jane, iid=iid, conditions=BELOW, now=T0)
    assert (
        price_alerts.check(conn, T0) == 0 and status(conn, aid)[0] == "ACTIVE"
    )  # 200 is not below 195
    quote(conn, iid, 190, minute(40))
    assert price_alerts.check(conn, minute(40)) == 1
    state, why, at = status(conn, aid)
    assert state == "TRIGGERED" and "190.00 < prev_low 195.00" in why and at == minute(40)
    assert price_alerts.check(conn, minute(41)) == 0
    assert conn.execute("SELECT count(*) FROM paper_order").fetchone() == (0,)


def test_a_stale_price_decides_nothing_and_the_five_minute_job_checks_alerts(env):
    conn, jane, iid = env
    aid = price_alerts.create(conn, jane, iid=iid, conditions=BELOW, now=T0)
    quote(conn, iid, 190, T0)
    jobs.process_orders(conn, T0 + timedelta(hours=1))
    assert status(conn, aid)[0] == "ACTIVE"
    jobs.process_orders(conn, T0)
    assert status(conn, aid)[0] == "TRIGGERED"


def test_a_rearmed_alert_fires_again_and_only_its_owner_can_touch_it(env):
    conn, jane, iid = env
    bob = add_user(conn, SimClock(T0), "TRADER", "bob@example.com")
    aid = price_alerts.create(conn, jane, iid=iid, conditions=BELOW, now=T0)
    quote(conn, iid, 190, T0)
    price_alerts.check(conn, T0)
    assert not price_alerts.rearm(conn, bob, aid) and not price_alerts.remove(conn, bob, aid)
    assert price_alerts.list_alerts(conn, bob) == []
    assert price_alerts.rearm(conn, jane, aid) and status(conn, aid) == ("ACTIVE", None, None)
    assert price_alerts.check(conn, T0) == 1
    assert [a["symbol"] for a in price_alerts.list_alerts(conn, jane, instrument_id=iid)] == ["AAA"]
    assert price_alerts.remove(conn, jane, aid) and price_alerts.list_alerts(conn, jane) == []


@pytest.mark.parametrize(
    "conds",
    [
        [],
        [{"left": "price", "op": "<", "right": "entry:-5"}],
        [{"left": "price", "op": "=", "right": "1"}],
    ],
    ids=["none", "needs a buy", "bad op"],
)
def test_rules_that_cannot_be_an_alert_are_refused(env, conds):
    conn, jane, iid = env
    with pytest.raises(price_alerts.AlertError):
        price_alerts.create(conn, jane, iid=iid, conditions=conds, now=T0)


def test_an_unknown_stock_and_too_many_alerts_are_refused(env, monkeypatch):
    conn, jane, iid = env
    with pytest.raises(price_alerts.NoSuchStock):
        price_alerts.create(conn, jane, iid=iid + 999, conditions=BELOW, now=T0)
    monkeypatch.setattr(price_alerts, "MAX_ALERTS", 1)
    price_alerts.create(conn, jane, iid=iid, conditions=BELOW, now=T0)
    with pytest.raises(price_alerts.AlertError, match="at most 1"):
        price_alerts.create(conn, jane, iid=iid, conditions=BELOW, now=T0)


def test_telegram_tells_the_owner_once_per_firing(env):
    conn, jane, iid = env
    conn.execute(
        "INSERT INTO telegram_link (user_id, chat_id, linked_at) VALUES (%s, 77, %s)",
        (jane, T0 - timedelta(days=1)),
    )
    price_alerts.create(conn, jane, iid=iid, conditions=BELOW, now=T0)
    quote(conn, iid, 190, T0)
    price_alerts.check(conn, T0)
    got = []
    send = lambda chat, text, buttons=None: got.append((chat, text)) or True  # noqa: E731
    telegram.sweep_alerts(conn, send, T0)
    telegram.sweep_alerts(conn, send, minute(40))
    assert len(got) == 1 and got[0][0] == 77 and "AAA" in got[0][1] and "prev_low" in got[0][1]


def test_the_routes_make_list_rearm_and_remove_only_the_callers_alerts(conn, pg_url, tmp_path):
    migrate(conn)
    repo = InstrumentRepo(conn)
    iid = repo.add_instrument(repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE"), "AAA")
    clock = SimClock(T0)
    app = make_app(pg_url, tmp_path, portal=settings(clock))
    for email in ("jane@example.com", "bob@example.com"):
        portal_user(conn, clock, "VIEWER", email)
    c, bob = sign_in(app, "jane@example.com"), sign_in(app, "bob@example.com")
    made = c.post("/api/market/alerts", json={"instrument_id": iid, "conditions": BELOW})
    assert made.status_code == 200, made.text
    aid = made.json()["alert_id"]
    one = c.get("/api/market/alerts", params={"instrument_id": iid}).json()["alerts"]
    assert [(a["alert_id"], a["symbol"], a["status"], a["triggered_at"]) for a in one] == [
        (aid, "AAA", "ACTIVE", None)
    ]
    assert bob.get("/api/market/alerts").json() == {"alerts": []}
    assert bob.delete(f"/api/market/alerts/{aid}").status_code == 404
    assert c.post(f"/api/market/alerts/{aid}/rearm").status_code == 200
    unknown = {"instrument_id": iid + 999, "conditions": BELOW}
    assert c.post("/api/market/alerts", json=unknown).status_code == 404
    needs_buy = {
        "instrument_id": iid,
        "conditions": [{"left": "price", "op": "<", "right": "entry"}],
    }
    assert c.post("/api/market/alerts", json=needs_buy).status_code == 400
    assert c.delete(f"/api/market/alerts/{aid}").status_code == 200
    assert c.post(f"/api/market/alerts/{aid}/rearm").status_code == 404
    assert TestClient(app).get("/api/market/alerts").status_code == 401
