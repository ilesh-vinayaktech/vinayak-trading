from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.paper import book
from tests.support.bt import put_bars
from tests.support.portal import add_user, enrol_second_factor, make_app, settings, sign_in
from tests.support.research_lock import anchor_open_lock

pytestmark = pytest.mark.integration
START = datetime(2026, 11, 11, 10, 0, tzinfo=UTC)
TODAY = date(2026, 11, 11)
CREATE = {
    "initial_cash": "100000",
    "universe": "nifty100",
    "max_instruments": 50,
    "timeframe": "1D",
    "params": {"entry_rsi": 30},
}


@pytest.fixture
def env(conn, pg_url, tmp_path):
    migrate(conn)
    anchor_open_lock(conn)
    clock = SimClock(START)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = {s: repo.add_instrument(x, s) for s in ("AAA", "BBB")}
    for i in ids.values():
        repo.add_terms(i, date(2000, 1, 1), None, D(1), D("0.05"), D(1))
    put_bars(conn, ids["AAA"], {TODAY - timedelta(days=1): D("200"), TODAY: D("210")})
    return conn, make_app(pg_url, tmp_path, portal=settings(clock)), clock, ids


def trader(conn, app, clock, email="jane@example.com"):
    uid = add_user(conn, clock, "TRADER", email)
    return uid, sign_in(app, email)


def owner(conn, app, clock, email="boss@example.com"):
    uid = add_user(conn, clock, "ADMIN", email)
    c = sign_in(app, email)
    enrol_second_factor(c, clock)
    return uid, c


def order(conn, uid, iid, status="PENDING", side="BUY", qty=10, expires_in=timedelta(hours=20)):
    return conn.execute(
        "INSERT INTO paper_order (user_id, decision_day, instrument_id, side, qty, ref_price, reason, status, created_at, not_before, expires_at)"
        " VALUES (%s,%s,%s,%s,%s,200,'entry: oversold in an uptrend',%s,%s,%s,%s) RETURNING order_id",
        (uid, TODAY, iid, side, qty, status, START, START, START + expires_in),
    ).fetchone()[0]


def accounts(conn, *users):
    for u in users:
        book.create_account(
            conn,
            u,
            strategy_id="trend_pullback",
            params={},
            initial_cash=D(100000),
            started_on=TODAY,
            now=START,
        )


def audit_actions(conn, like):
    rows = conn.execute(
        "SELECT action FROM portal_audit WHERE action LIKE %s ORDER BY audit_id", (like,)
    )
    return [r[0] for r in rows]


def test_only_people_who_may_trade_can_use_the_paper_routes(env):
    conn, app, clock, _ = env
    add_user(conn, clock, "VIEWER", "viewer@example.com")
    add_user(conn, clock, "TRADER", "jane@example.com")
    viewer = sign_in(app, "viewer@example.com")
    routes = [
        ("GET", "/api/paper/account"),
        ("POST", "/api/paper/account"),
        ("POST", "/api/paper/account/settings"),
        ("GET", "/api/paper/summary"),
        ("GET", "/api/paper/orders"),
        ("POST", "/api/paper/orders/x/approve"),
        ("POST", "/api/paper/orders/x/reject"),
        ("GET", "/api/paper/runs"),
    ]
    for method, path in routes:
        body = {} if method == "POST" else None
        assert viewer.request(method, path, json=body).status_code == 403, path
        assert TestClient(app).request(method, path, json=body).status_code == 401, path
    jane = sign_in(app, "jane@example.com")
    assert jane.get("/api/paper/account").status_code == 200
    # candidate-level holdout state is for the owner alone (policy v3 section 5): a trader is refused, whatever the state
    assert jane.get("/api/paper/definitions").status_code == 403
    assert jane.post("/api/paper/definitions/1/start").status_code == 403
    assert viewer.get("/api/paper/definitions").status_code == 403
    assert TestClient(app).get("/api/paper/definitions").status_code == 401


def test_no_account_yet_shows_the_choices_that_exist(env):
    conn, app, clock, _ = env
    _, c = trader(conn, app, clock)
    d = c.get("/api/paper/account").json()
    assert d["label"] == "UNVALIDATED" and d["account"] is None
    assert [u["key"] for u in d["options"]["universes"]] == [
        "nifty50",
        "nifty100",
        "nifty200",
        "midcap100",
        "nifty500",
    ]
    assert [(t["key"], t["available"]) for t in d["options"]["timeframes"]] == [
        ("1D", True),
        ("1h", False),
        ("15m", False),
    ]
    grid = {
        "trend_sma": [100, 200],
        "entry_rsi": [20, 25, 30],
        "near_high": [50, 60, 70, 80, 90],
        "cooldown": [0, 10, 20, 40],
        "max_positions": [5, 10, 20],
    }
    assert d["options"]["params"] == grid
    assert d["options"]["ride_params"] == {
        "breakout": [20, 55],
        "near_high": [50, 60, 70, 80, 90],
        "cooldown": [0, 10, 20, 40],
        "max_positions": [5, 10, 20],
    }


def test_an_account_is_started_with_the_chosen_settings_once_and_audited(env):
    conn, app, clock, _ = env
    _, c = trader(conn, app, clock)
    assert c.post("/api/paper/account", json=CREATE).json() == {"ok": True}
    a = c.get("/api/paper/account").json()["account"]
    assert a == {
        "strategy_id": "trend_pullback", "enabled": True, "mode": "PAPER", "initial_cash": "100000",
        "started_on": "2026-11-11", "attention": None, "universe": "nifty100", "max_instruments": 50,
        "timeframe": "1D", "params": {"trend_sma": 200, "entry_rsi": 30, "near_high": 90, "cooldown": 20, "max_positions": 10},
        "screen": None, "definition": None, "config_id": None,  # no saved strategy picked for it yet
    }  # fmt: skip
    assert c.post("/api/paper/account", json=CREATE).status_code == 400  # already has one
    other, c2 = trader(conn, app, clock, "bob@example.com")
    bad = {
        "universe": {**CREATE, "universe": "nifty9000"},
        "timeframe": {**CREATE, "timeframe": "15m"},
        "params": {**CREATE, "params": {"entry_rsi": 99}},
        "unknown param": {**CREATE, "params": {"nope": 1}},
    }
    for why, body in bad.items():
        assert c2.post("/api/paper/account", json=body).status_code == 400, why
    assert c2.post("/api/paper/account", json={**CREATE, "initial_cash": "0"}).status_code == 422
    assert c2.post("/api/paper/account", json={**CREATE, "max_instruments": 3}).status_code == 422
    assert book.get_account(conn, other) is None  # nothing half-created
    assert audit_actions(conn, "paper.%") == ["paper.account_created"]


def test_the_settings_can_be_changed_cleared_and_switched_off(env):
    conn, app, clock, _ = env
    uid, c = trader(conn, app, clock)
    assert (
        c.post("/api/paper/account/settings", json={"universe": "nifty50"}).status_code == 404
    )  # nothing to change yet
    c.post("/api/paper/account", json=CREATE)
    body = {"universe": "nifty500", "max_instruments": 100, "params": {"max_positions": 5}}
    assert c.post("/api/paper/account/settings", json=body).json() == {"ok": True}
    a = book.get_account(conn, uid)
    assert (a["universe"], a["max_instruments"]) == ("nifty500", 100)
    assert (a["params"]["max_positions"], a["params"]["entry_rsi"]) == (5, 30)
    assert c.post("/api/paper/account/settings", json={"max_instruments": None}).json() == {
        "ok": True
    }
    assert (
        book.get_account(conn, uid)["max_instruments"] is None
    )  # an explicit null means the whole index
    assert c.post("/api/paper/account/settings", json={"universe": "nifty200"}).json() == {
        "ok": True
    }
    assert book.get_account(conn, uid)["max_instruments"] is None  # leaving it out changes nothing
    assert c.post("/api/paper/account/settings", json={"enabled": False}).json() == {"ok": True}
    assert book.get_account(conn, uid)["enabled"] is False
    for bad in ({"universe": "x"}, {"timeframe": "1h"}, {"params": {"exit_rsi": 1}}):
        assert c.post("/api/paper/account/settings", json=bad).status_code == 400
    assert audit_actions(conn, "paper.settings_changed") == ["paper.settings_changed"] * 4


def test_the_summary_values_the_account_at_the_latest_prices_and_hides_other_peoples_accounts(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    other, c2 = trader(conn, app, clock, "bob@example.com")
    accounts(conn, uid, other)
    book.record_fill(
        conn,
        uid,
        day=TODAY,
        side="BUY",
        iid=ids["AAA"],
        qty=D(100),
        price=D("200"),
        commission=D("5"),
        charges=[("STT", D("2.5"))],
        ref="r1",
        now=START,
    )
    book.record_fill(
        conn,
        other,
        day=TODAY,
        side="BUY",
        iid=ids["AAA"],
        qty=D(1),
        price=D("200"),
        commission=D(0),
        charges=[],
        ref="r2",
        now=START,
    )
    conn.execute(
        "INSERT INTO paper_equity (user_id, day, equity, cash) VALUES (%s,%s,100000,100000),(%s,%s,100992.5,79992.5)",
        (uid, TODAY - timedelta(days=1), uid, TODAY),
    )
    order(conn, uid, ids["BBB"])
    order(conn, uid, ids["BBB"], status="REJECTED")
    s = c.get("/api/paper/summary").json()
    assert (s["cash"], s["invested"], s["equity"]) == ("79992.5", "21000", "100992.5")
    assert s["pnl"] == {"realized": "0", "unrealized": "1000", "fees": "7.5", "net": "992.5"}
    assert s["positions"] == [
        {"instrument_id": ids["AAA"], "symbol": "AAA", "qty": "100", "avg_cost": "200", "last_price": "210", "value": "21000", "unrealized": "1000", "upcoming": []}
    ]  # fmt: skip
    assert [p["day"] for p in s["equity_curve"]] == ["2026-11-10", "2026-11-11"] and s[
        "pending_orders"
    ] == 1
    assert c2.get("/api/paper/summary").json()["positions"][0]["qty"] == "1"


def test_a_holding_or_an_open_order_with_an_action_coming_within_ten_days_carries_a_warning(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    book.record_fill(conn, uid, day=TODAY, side="BUY", iid=ids["AAA"], qty=D(100), price=D("200"),
                     commission=D(0), charges=[], ref="r1", now=START)  # fmt: skip
    waiting = order(conn, uid, ids["BBB"])
    answered = order(conn, uid, ids["BBB"], status="REJECTED")
    for iid, ex, kind, amount, subject in (
        (
            ids["AAA"],
            "2026-11-20",
            "dividend",
            7,
            "Interim Dividend - Rs 7 Per Share",
        ),  # 9 days away
        (ids["AAA"], "2026-12-30", "bonus", None, "Bonus 1:1"),  # far away: not a warning yet
        (ids["BBB"], "2026-11-15", "split", None, "Face Value Split"),  # 4 days away
        (
            ids["BBB"],
            "2026-11-10",
            "dividend",
            3,
            "Interim Dividend - Rs 3 Per Share",
        ),  # already passed
    ):
        conn.execute(
            "INSERT INTO corporate_action_upcoming (instrument_id, ex_date, kind, status, amount, subject, fetched_at)"
            " VALUES (%s,%s,%s,'ok',%s,%s,%s)", (iid, ex, kind, amount, subject, START))  # fmt: skip
    held = c.get("/api/paper/summary").json()["positions"][0]["upcoming"]
    assert [(u["ex_date"], u["kind"], u["amount"]) for u in held] == [
        ("2026-11-20", "dividend", "7")
    ]
    assert held[0]["subject"] == "Interim Dividend - Rs 7 Per Share"
    rows = {r["order_id"]: r for r in c.get("/api/paper/orders").json()["orders"]}
    assert [(u["ex_date"], u["kind"]) for u in rows[str(waiting)]["upcoming"]] == [
        ("2026-11-15", "split")
    ]
    assert rows[str(answered)]["upcoming"] == []  # a decided order has nothing left to warn about


def test_a_holding_with_no_price_is_valued_at_what_it_cost(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    book.record_fill(
        conn,
        uid,
        day=TODAY,
        side="BUY",
        iid=ids["BBB"],
        qty=D(10),
        price=D(50),
        commission=D(0),
        charges=[],
        ref="r",
        now=START,
    )
    p = c.get("/api/paper/summary").json()["positions"][0]
    assert (p["last_price"], p["value"], p["unrealized"]) == ("50", "500", "0")


def test_an_account_with_nothing_yet_summarises_as_all_cash(env):
    conn, app, clock, _ = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    s = c.get("/api/paper/summary").json()
    assert (s["equity"], s["cash"], s["invested"], s["positions"], s["equity_curve"]) == (
        "100000",
        "100000",
        "0",
        [],
        [],
    )
    _, nobody = trader(conn, app, clock, "none@example.com")
    assert nobody.get("/api/paper/summary").status_code == 404  # no account to summarise


def test_orders_are_listed_filtered_and_answered_by_their_owner_only(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    other, c2 = trader(conn, app, clock, "bob@example.com")
    accounts(conn, uid, other)
    keep, drop = order(conn, uid, ids["AAA"]), order(conn, uid, ids["BBB"], side="SELL")
    stale = order(conn, uid, ids["BBB"], expires_in=-timedelta(hours=1))
    theirs = order(conn, other, ids["AAA"])
    rows = c.get("/api/paper/orders").json()["orders"]
    assert {r["order_id"] for r in rows} == {str(keep), str(drop), str(stale)}
    first = next(r for r in rows if r["order_id"] == str(keep))
    assert first == {
        "order_id": str(keep), "instrument_id": ids["AAA"], "symbol": "AAA", "side": "BUY", "qty": "10", "ref_price": "200",
        "reason": "entry: oversold in an uptrend", "status": "PENDING", "decision_day": "2026-11-11",
        "created_at": START.isoformat(), "expires_at": (START + timedelta(hours=20)).isoformat(),
        "fill_price": None, "fill_commission": None, "fill_day": None, "failure": None, "order_type": "MARKET", "limit_price": None, "tick_size": "0.05",
        "upcoming": [], "strategy": "Trend pullback",
    }  # fmt: skip
    assert c.get("/api/paper/orders?status=FILLED,REJECTED").json()["orders"] == []
    assert (
        c.get("/api/paper/orders?status=bogus").json()["orders"] == []
    )  # an unknown status matches nothing, not everything
    assert c.post(f"/api/paper/orders/{keep}/approve").json() == {"ok": True}
    assert c.post(f"/api/paper/orders/{drop}/reject").json() == {"ok": True}
    approved = c.get("/api/paper/orders?status=APPROVED").json()["orders"]
    assert {r["order_id"] for r in approved} == {str(keep)}
    assert c.post(f"/api/paper/orders/{keep}/approve").status_code == 400  # already answered
    assert c.post(f"/api/paper/orders/{stale}/approve").status_code == 400  # past its time
    assert (
        c.post(f"/api/paper/orders/{theirs}/approve").status_code == 404
    )  # someone else's looks like it does not exist
    assert c.post("/api/paper/orders/not-a-uuid/approve").status_code == 404
    assert c2.get("/api/paper/orders").json()["orders"][0]["status"] == "PENDING"
    assert audit_actions(conn, "paper.order%") == ["paper.order_approved", "paper.order_rejected"]


def test_the_decision_log_lists_recent_runs_with_the_reason_and_how_many_orders(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    order(conn, uid, ids["AAA"])
    order(conn, uid, ids["BBB"])
    runs = (
        (TODAY, "PROPOSED", {"label": "UNVALIDATED", "universe": {"universe": "nifty200"}}),
        (TODAY - timedelta(days=1), "ERROR", {"reason": "no nifty200_list in the lake"}),
    )
    for day, status, detail in runs:
        conn.execute(
            "INSERT INTO paper_run (user_id, decision_day, strategy_id, strategy_version, params_hash, status, detail, created_at) VALUES (%s,%s,'trend_pullback','1','h',%s,%s,%s)",
            (uid, day, status, Jsonb(detail), START),
        )
    assert c.get("/api/paper/runs").json()["runs"] == [
        {"decision_day": "2026-11-11", "status": "PROPOSED", "reason": None, "orders": 2, "universe": "nifty200", "strategy_version": "1", "created_at": START.isoformat()},
        {"decision_day": "2026-11-10", "status": "ERROR", "reason": "no nifty200_list in the lake", "orders": 0, "universe": None, "strategy_version": "1", "created_at": START.isoformat()},
    ]  # fmt: skip


def test_approving_with_a_limit_price_stores_it_and_a_bad_limit_is_a_400(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    bad, good = order(conn, uid, ids["AAA"]), order(conn, uid, ids["BBB"])  # ref 200
    for body, text in [
        ({"order_type": "LIMIT"}, "needs a limit price"),
        ({"order_type": "LIMIT", "limit_price": "100"}, "more than 20%"),
        ({"order_type": "MARKET", "limit_price": "200"}, "no limit price"),
    ]:
        r = c.post(f"/api/paper/orders/{bad}/approve", json=body)
        assert r.status_code == 400 and text in r.json()["detail"]
    assert (
        c.post(f"/api/paper/orders/{bad}/approve", json={"order_type": "STOP"}).status_code == 422
    )
    assert (
        c.post(
            f"/api/paper/orders/{good}/approve",
            json={"order_type": "LIMIT", "limit_price": "199.5"},
        ).status_code
        == 200
    )
    got = {r["order_id"]: r for r in c.get("/api/paper/orders").json()["orders"]}
    assert (got[str(good)]["order_type"], got[str(good)]["limit_price"]) == ("LIMIT", "199.5")
    assert c.post(f"/api/paper/orders/{bad}/approve").status_code == 200  # no body: a market order


def test_a_strategy_definition_cannot_be_started_before_the_global_holdout_and_the_refusal_is_not_audited(
    env,
):
    conn, app, clock, _ = env
    uid, c = owner(conn, app, clock)
    accounts(conn, uid)
    got = c.get("/api/paper/definitions").json()
    assert got == {"label": "UNVALIDATED", "definitions": []}  # no study has a passed verdict yet
    refused = c.post("/api/paper/definitions/1/start")
    assert refused.status_code == 400 and "no such definition study" in refused.json()["detail"]
    assert audit_actions(conn, "paper.definition%") == []
    assert c.get("/api/paper/account").json()["account"]["definition"] is None
    nobody = owner(conn, app, clock, "joe@example.com")[1]
    assert nobody.post("/api/paper/definitions/1/start").status_code == 404  # no paper account yet


def test_an_order_past_its_answer_by_time_reads_as_expired_even_if_the_job_has_not_run(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    late = order(
        conn, uid, ids["BBB"], expires_in=timedelta(hours=-1)
    )  # answer-by time already passed
    unpaid = order(conn, uid, ids["BBB"], status="APPROVED", expires_in=timedelta(hours=-1))
    live = order(conn, uid, ids["BBB"])
    rows = {r["order_id"]: r["status"] for r in c.get("/api/paper/orders").json()["orders"]}
    assert (
        rows[str(late)] == "EXPIRED"
        and rows[str(unpaid)] == "FAILED"
        and rows[str(live)] == "PENDING"
    )
    assert (
        c.post(f"/api/paper/orders/{late}/approve", json={}).status_code != 200
    )  # and it cannot be answered
    conn.execute(
        "UPDATE paper_order SET status='PENDING', expires_at=%s WHERE order_id=%s",
        (START - timedelta(hours=1), late),
    )
    assert (
        c.get("/api/paper/summary").json()["pending_orders"] == 1
    )  # only the live one needs an answer


def filled(conn, uid, iid, side, qty, price, day, reason, lines, decision_day=None):
    conn.execute(
        "INSERT INTO paper_order (user_id, decision_day, instrument_id, side, qty, ref_price, reason, status, created_at, not_before, expires_at, fill_day, fill_price, fill_charges, filled_at)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,'FILLED',%s,%s,%s,%s,%s,%s,%s)",
        (uid, decision_day or day, iid, side, qty, price, reason, START, START, START + timedelta(hours=20), day, price, Jsonb({"lines": lines}), START),
    )  # fmt: skip


def test_the_journal_pairs_fills_into_closed_trades_with_their_reasons_and_total_charges(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    assert c.get("/api/paper/journal").json()["summary"]["trades"] == 0
    filled(
        conn,
        uid,
        ids["AAA"],
        "BUY",
        10,
        100,
        TODAY - timedelta(days=10),
        "entry: breakout",
        [["COMMISSION", "5"], ["STT", "5"]],
    )
    filled(
        conn,
        uid,
        ids["AAA"],
        "SELL",
        10,
        110,
        TODAY,
        "exit: stop",
        [["COMMISSION", "5"], ["STT", "5"]],
    )
    filled(conn, uid, ids["BBB"], "BUY", 5, 50, TODAY, "entry: still held", [])
    j = c.get("/api/paper/journal").json()
    assert (
        j["summary"]["trades"] == 1
        and j["summary"]["net_pnl"] == "80"
        and j["summary"]["win_rate_pct"] == 100.0
    )
    t = j["trades"][0]
    assert t["instrument_id"] == ids["AAA"]
    assert (t["symbol"], t["days"], t["entry_reason"], t["exit_reason"], t["pnl"]) == (
        "AAA",
        10,
        "entry: breakout",
        "exit: stop",
        "80",
    )
    assert t["return_pct"] == pytest.approx(8.0) and t["entry_odds_pct"] is None
    other, c2 = trader(conn, app, clock, "bob@example.com")
    accounts(conn, other)
    assert (
        c2.get("/api/paper/journal").json()["trades"] == []
    )  # nobody sees another person's trades


def test_the_risk_view_weighs_the_book_with_cash_and_says_when_history_is_too_short(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    book.record_fill(
        conn,
        uid,
        day=TODAY,
        side="BUY",
        iid=ids["AAA"],
        qty=D(100),
        price=D("200"),
        commission=D(0),
        charges=[],
        ref="r1",
        now=START,
    )
    r = c.get("/api/paper/risk").json()
    assert r["top"]["symbol"] == "AAA" and r["top"]["pct"] == pytest.approx(
        100 * 21000 / 101000
    )  # cash 80,000 after paying 20,000, shares now worth 21,000
    assert r["cash_pct"] == pytest.approx(100 * 80000 / 101000) and r[
        "effective_names"
    ] == pytest.approx(1.0)
    assert r["beta"] is None and r["volatility_pct"] is None  # two bars are not enough to say
    assert r["sectors"][0]["sector"] == "Unclassified"


def test_the_impact_of_a_waiting_order_uses_the_account_the_stocks_risk_and_its_industry(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    day = TODAY - timedelta(days=1)
    prices = {}
    while len(prices) < 60:
        if day.weekday() < 5:
            prices[day] = D(100 + len(prices) % 5)
        day -= timedelta(days=1)
    put_bars(conn, ids["BBB"], prices)  # BBB has a history, AAA (two bars) does not
    for sym in ("AAA", "BBB"):
        conn.execute(
            "INSERT INTO instrument_sector (instrument_id, sector, effective_from, source_sha256, ingested_at) VALUES (%s,'Banks',%s,'x',now())",
            (ids[sym], date(2026, 1, 1)),
        )
    book.record_fill(
        conn,
        uid,
        day=TODAY,
        side="BUY",
        iid=ids["AAA"],
        qty=D(100),
        price=D(200),
        commission=D(0),
        charges=[],
        ref="r1",
        now=START,
    )  # Rs 21,000 of AAA, in Banks
    big = order(
        conn, uid, ids["BBB"], qty=3000
    )  # 3000 x 200 (the helper's ref price) = Rs 6 lakh into a Rs 1 lakh account
    got = c.get("/api/paper/orders/impact").json()["impacts"]
    assert set(got) == {str(big)}
    i = got[str(big)]
    assert i["industry"] == "Banks" and i["industry_pct_before"] == pytest.approx(
        100 * 21000 / 101000
    )
    assert (
        i["pct_of_equity"] == pytest.approx(100 * 600000 / 101000)
        and i["risk_if_stopped"] > 0
        and i["stop_price"] < 200
    )
    assert any("would be" in w for w in i["warnings"]) and any(
        "cash" in w for w in i["warnings"]
    )  # far too big for this account
    order(conn, uid, ids["AAA"], status="REJECTED")
    assert set(c.get("/api/paper/orders/impact").json()["impacts"]) == {
        str(big)
    }  # only orders waiting for an answer
    other, c2 = trader(conn, app, clock, "bob@example.com")
    assert (
        c2.get("/api/paper/orders/impact").status_code == 404
    )  # no account: nothing to show, and never someone else's


def test_the_pre_trade_ticket_scores_a_buy_not_placed_yet_and_lists_announced_actions(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    got = c.get(f"/api/paper/ticket?instrument_id={ids['AAA']}&qty=3000&price=200").json()
    assert got["price"] == "200"
    assert got["impact"]["pct_of_equity"] == pytest.approx(100 * 600000 / 100000)
    assert any("cash" in w for w in got["impact"]["warnings"]) and got["upcoming"] == []
    assert c.get(f"/api/paper/ticket?instrument_id={ids['AAA']}&qty=0").status_code == 422
    other, c2 = trader(conn, app, clock, "bob@example.com")
    assert c2.get(f"/api/paper/ticket?instrument_id={ids['AAA']}&qty=1&price=1").status_code == 404


def test_the_scoreboard_compares_the_account_with_the_market_and_stays_too_early_on_a_young_account(
    env,
):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    conn.execute(
        "INSERT INTO paper_equity (user_id, day, equity, cash) VALUES (%s,%s,110000,110000)",
        (uid, TODAY),
    )
    got = c.get("/api/paper/scoreboard").json()
    assert (
        got["verdict"] == "too_early"
        and got["days"] == 1
        and got["return_pct"] == pytest.approx(10.0)
    )
    assert got["benchmark_pct"] is None and got["benchmark"].startswith(
        "Nifty 200"
    )  # no index closes stored here
    other, c2 = trader(conn, app, clock, "bob@example.com")
    assert c2.get("/api/paper/scoreboard").status_code == 404


def test_the_random_basket_pool_is_the_most_traded_stocks_priced_by_kite_on_the_account_days(env):
    from algo.api.paper_routes import _liquid_returns

    conn, app, clock, ids = env
    for sym, (a, b, vol) in {"AAA": (100, 110, 1_000_000), "BBB": (200, 190, 5_000_000)}.items():
        for day, close in ((TODAY - timedelta(days=5), a), (TODAY, b)):
            conn.execute(
                "INSERT INTO bar_1d (instrument_id,ts,open,high,low,close,volume,source,dataset_version,ingested_at) VALUES (%s,%s,%s,%s,%s,%s,%s,'kite',1,now())",
                (
                    ids[sym],
                    datetime(day.year, day.month, day.day, 3, 45, tzinfo=UTC),
                    close,
                    close,
                    close,
                    close,
                    vol,
                ),
            )
    got = _liquid_returns(
        conn, TODAY - timedelta(days=3), TODAY
    )  # the start day has no bar: the one before it prices the start
    assert sorted(got) == pytest.approx([-5.0, 10.0])


def test_the_impact_adds_the_phase_of_the_sector_indices_and_still_works_when_that_analysis_is_down(
    env, monkeypatch
):
    from algo.api import zone_routes

    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    waiting = order(conn, uid, ids["BBB"])
    monkeypatch.setattr(
        zone_routes,
        "_groups",
        lambda request, conn, by: (
            {"PSU bank": [ids["BBB"]], "Bank": [ids["AAA"], ids["BBB"]], "IT": [ids["AAA"]]},
            {"PSU bank": "NIFTY PSU BANK", "Bank": "NIFTY BANK", "IT": "NIFTY IT"},
            [],
        ),
    )
    rotation = {
        "industries": [
            {"name": "PSU bank", "phase": "Strong", "rank": 2},
            {"name": "Bank", "phase": "Fading", "rank": 5},
        ]
    }
    monkeypatch.setattr(zone_routes, "rotation_view", lambda request, who, conn, by: rotation)
    got = c.get("/api/paper/orders/impact").json()["impacts"][str(waiting)]
    assert got["sectors"] == [
        {"name": "PSU bank", "symbol": "NIFTY PSU BANK", "phase": "Strong", "rank": 2, "of": 2},
        {"name": "Bank", "symbol": "NIFTY BANK", "phase": "Fading", "rank": 5, "of": 2},
    ]  # IT has no analysis (too few stocks) so it is not listed
    monkeypatch.setattr(zone_routes, "rotation_view", lambda request, who, conn, by: 1 / 0)
    down = c.get("/api/paper/orders/impact")
    assert (
        down.status_code == 200 and down.json()["impacts"][str(waiting)]["sectors"] == []
    )  # the order can still be answered


def test_a_rejection_can_carry_a_reason_and_the_journal_counts_why_orders_were_not_taken(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)
    a, b, d, e = (order(conn, uid, ids["AAA"]) for _ in range(4))
    assert c.post(
        f"/api/paper/orders/{a}/reject",
        json={"reason": "too_big", "note": "Rs 2 lakh is too much for me"},
    ).json() == {"ok": True}
    assert c.post(f"/api/paper/orders/{b}/reject", json={"reason": "weak_sector"}).json() == {
        "ok": True
    }
    assert c.post(f"/api/paper/orders/{d}/reject").json() == {
        "ok": True
    }  # no body at all still works: an older screen, a script
    assert (
        c.post(f"/api/paper/orders/{e}/reject", json={"reason": "because"}).status_code == 422
    )  # not one of the offered reasons
    assert conn.execute(
        "SELECT decision_reason, decision_note FROM paper_order WHERE order_id=%s", (a,)
    ).fetchone() == ("too_big", "Rs 2 lakh is too much for me")
    assert conn.execute(
        "SELECT status, decision_reason FROM paper_order WHERE order_id=%s", (e,)
    ).fetchone() == ("PENDING", None)  # the bad request changed nothing
    order(conn, uid, ids["BBB"], status="EXPIRED")
    j = c.get("/api/paper/journal").json()["declined"]
    assert j["rejected"] == 3 and j["expired"] == 1
    assert {r["reason"]: r["count"] for r in j["reasons"]} == {
        "too_big": 1,
        "weak_sector": 1,
        "none": 1,
    }
    other, c2 = trader(conn, app, clock, "bob@example.com")
    accounts(conn, other)
    assert c2.get("/api/paper/journal").json()["declined"] == {
        "rejected": 0,
        "expired": 0,
        "reasons": [],
    }  # never someone else's


def test_every_order_says_which_strategy_proposed_it(env):
    conn, app, clock, ids = env
    uid, c = trader(conn, app, clock)
    accounts(conn, uid)  # a trend_pullback account with no saved strategy
    order(conn, uid, ids["AAA"])
    assert [o["strategy"] for o in c.get("/api/paper/orders").json()["orders"]] == [
        "Trend pullback"
    ]
    cfg = conn.execute(
        "INSERT INTO strategy_config (owner_user_id, name, strategy_id, universe, max_instruments, timeframe, params, created_at) VALUES (%s,'Momentum 12-1 daily','trend_pullback','nifty100',50,'1D','{}'::jsonb,%s) RETURNING config_id",
        (uid, START),
    ).fetchone()[0]
    conn.execute("UPDATE paper_account SET config_id=%s WHERE user_id=%s", (cfg, uid))
    assert [o["strategy"] for o in c.get("/api/paper/orders").json()["orders"]] == [
        "Momentum 12-1 daily"
    ]  # a saved name wins


MANUAL = {
    "qty": "10",
    "conditions": [
        {"left": "price", "op": "<", "right": "prev_low"},
        {"left": "price", "op": "<", "right": "entry:-5"},
    ],
}


def test_a_manual_buy_is_placed_listed_and_cancelled_only_by_its_owner(env):
    conn, app, clock, ids = env
    jane, cj = trader(conn, app, clock)
    _, cb = trader(conn, app, clock, "bob@example.com")
    accounts(conn, jane)
    body = {"instrument_id": ids["AAA"], **MANUAL}
    assert cb.post("/api/paper/manual-trades", json=body).status_code == 404  # bob has no account
    assert (
        cj.post("/api/paper/manual-trades", json={**body, "instrument_id": 999}).status_code == 404
    )
    assert (
        cj.post(
            "/api/paper/manual-trades",
            json={**body, "conditions": [{"left": "price", "op": "<", "right": "nonsense"}]},
        ).status_code
        == 400
    )
    assert cj.post("/api/paper/manual-trades", json={**body, "conditions": []}).status_code == 422
    made = cj.post("/api/paper/manual-trades", json=body)
    assert made.status_code == 200, made.text
    listed = cj.get(f"/api/paper/manual-trades?instrument_id={ids['AAA']}").json()["trades"]
    assert [(t["trade_id"], t["symbol"], t["status"], t["qty"]) for t in listed] == [
        (made.json()["trade_id"], "AAA", "WAITING", "10")
    ]
    assert cb.get("/api/paper/manual-trades").json()["trades"] == []
    assert (
        cj.post(f"/api/paper/manual-trades/{made.json()['trade_id']}/cancel").status_code == 400
    )  # not filled yet
    assert cb.post(f"/api/paper/manual-trades/{made.json()['trade_id']}/cancel").status_code == 404
    assert cj.post("/api/paper/manual-trades/not-an-id/cancel").status_code == 404
    assert audit_actions(conn, "paper.manual%") == ["paper.manual_buy"]
