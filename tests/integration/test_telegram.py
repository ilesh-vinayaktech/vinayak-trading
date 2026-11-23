from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.paper import book
from algo.portal import telegram
from tests.support.portal import add_user

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 23, 5, 0, tzinfo=UTC)


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    iid = repo.add_instrument(x, "AAA")
    clock = SimClock(NOW)
    users = [add_user(conn, clock, "TRADER", f"u{n}@example.com", name=f"User {n}") for n in (1, 2)]
    accounts = []
    for u in users:
        book.create_account(
            conn,
            u,
            strategy_id="s",
            params={},
            initial_cash=D(100_000),
            started_on=date(2026, 11, 2),
            now=NOW,
        )
        accounts.append(u)
    return conn, users, iid


def order(conn, account, iid, status="PENDING", at=NOW):
    return conn.execute(
        "INSERT INTO paper_order (user_id, decision_day, instrument_id, side, qty, ref_price, reason, status, created_at, not_before, expires_at, fill_price, filled_at)"
        " VALUES (%s,%s,%s,'BUY',10,100,'r',%s,%s,%s,%s,%s,%s) RETURNING order_id",
        (
            account,
            date(2026, 11, 20),
            iid,
            status,
            at,
            at,
            at + timedelta(days=1),
            101 if status == "FILLED" else None,
            at if status == "FILLED" else None,
        ),
    ).fetchone()[0]


def link(conn, user, chat):
    raw = telegram.start_link(conn, user, NOW)
    assert telegram.claim(conn, raw, chat, NOW) == user


def test_a_token_links_one_chat_once_and_a_second_use_is_refused(env):
    conn, (a, _), _ = env
    raw = telegram.start_link(conn, a, NOW)
    assert telegram.claim(conn, raw, 111, NOW) == a
    assert telegram.claim(conn, raw, 222, NOW) is None  # spent
    assert (
        telegram.claim(conn, telegram.start_link(conn, a, NOW), 333, NOW + timedelta(minutes=11))
        is None
    )  # expired
    assert telegram.linked_user(conn, 111)[0] == a and telegram.linked_user(conn, 222) is None


def test_an_alert_goes_only_to_the_owners_chat_once(env):
    conn, (a, b), iid = env
    link(conn, a, 111)
    link(conn, b, 222)
    order(conn, a, iid)
    sent = []
    assert telegram.sweep(conn, lambda c, t: sent.append((c, t)) or True, NOW) == 1
    assert [c for c, _ in sent] == [111] and "BUY 10 AAA" in sent[0][1]  # never user B's chat
    assert telegram.sweep(conn, lambda c, t: True, NOW) == 0  # not repeated


def test_an_unlinked_user_gets_nothing_and_a_failed_send_is_retried(env):
    conn, (a, b), iid = env
    link(conn, a, 111)
    order(conn, a, iid)
    order(conn, b, iid)  # b never linked
    assert telegram.sweep(conn, lambda c, t: False, NOW) == 0  # Telegram down
    assert telegram.sweep(conn, lambda c, t: True, NOW) == 1


def test_orders_before_the_link_and_old_ones_are_not_sent(env):
    conn, (a, _), iid = env
    order(conn, a, iid, at=NOW - timedelta(hours=1))
    link(conn, a, 111)
    order(conn, a, iid, "FILLED", at=NOW - timedelta(days=3))
    assert telegram.sweep(conn, lambda c, t: True, NOW) == 0


def test_the_bot_answers_only_linked_chats_and_stop_disconnects(env):
    conn, (a, _), _ = env
    assert "not connected" in telegram.handle(conn, 999, "/status", NOW)
    assert "not valid" in telegram.handle(conn, 999, "/start nope", NOW)
    raw = telegram.start_link(conn, a, NOW)
    assert "Connected as User 1" in telegram.handle(conn, 111, f"/start {raw}", NOW)
    assert "waiting for your approval: 0" in telegram.handle(conn, 111, "/status", NOW)
    assert "Disconnected" in telegram.handle(conn, 111, "/stop", NOW)
    assert "not connected" in telegram.handle(conn, 111, "/status", NOW)


def test_a_linked_chat_is_told_what_it_can_do(env):
    conn, (a, _), _ = env
    assert "/help" not in telegram.handle(
        conn, 999, "/help", NOW
    )  # an unlinked chat is only told how to connect
    raw = telegram.start_link(conn, a, NOW)
    connected = telegram.handle(conn, 111, f"/start {raw}", NOW)
    for cmd in ("/status", "/pnl", "/positions", "/help", "/stop"):
        assert cmd in connected  # the connect reply carries the command list
        assert cmd in telegram.handle(conn, 111, "/help", NOW)
        assert cmd in telegram.handle(conn, 111, "/start", NOW)  # a bare /start is "what can I do"
        assert cmd in telegram.handle(
            conn, 111, "hello?", NOW
        )  # so is anything it does not understand


def test_kill_switch_changes_reach_everyone_it_affects_and_only_once(env):
    conn, (a, b), _ = env
    link(conn, a, 111)
    link(conn, b, 222)
    conn.execute("UPDATE paper_account SET strategy_id='other' WHERE user_id=%s", (b,))
    conn.execute(
        "INSERT INTO kill_switch_event (ts, scope, mode, by_who, reason) VALUES (%s,NULL,'PAUSE','op','bad data')",
        (NOW,),
    )
    conn.execute(
        "INSERT INTO kill_switch_event (ts, scope, mode, by_who, reason) VALUES (%s,'s','CANCEL','op','strategy s broke')",
        (NOW,),
    )
    sent = []
    send = lambda c, t: sent.append((c, t)) or True  # noqa: E731
    assert (
        telegram.sweep_alerts(conn, send, NOW) == 3
    )  # global to both, the strategy one only to the owner of an 's' account
    assert sorted((c, "strategy s" in t) for c, t in sent) == [
        (111, False),
        (111, True),
        (222, False),
    ]
    assert telegram.sweep_alerts(conn, send, NOW) == 0


def test_an_account_that_needs_attention_alerts_its_owner_only(env):
    conn, (a, b), _ = env
    link(conn, a, 111)
    link(conn, b, 222)
    conn.execute(
        "UPDATE paper_account SET attention='a rights issue needs a decision' WHERE user_id=%s",
        (a,),
    )
    sent = []
    assert telegram.sweep_alerts(conn, lambda c, t: sent.append((c, t)) or True, NOW) == 1
    assert sent[0][0] == 111 and "rights issue" in sent[0][1]


def test_live_account_orders_are_marked_live(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    conn.execute("UPDATE paper_account SET mode='LIVE' WHERE user_id=%s", (a,))
    order(conn, a, iid)
    sent = []
    telegram.sweep(conn, lambda c, t: sent.append(t) or True, NOW)
    assert sent[0].startswith("Proposed: [LIVE] BUY 10 AAA")


def test_pnl_and_positions_answer_for_the_users_own_accounts(env):
    conn, (a, _), _ = env
    link(conn, a, 111)
    assert "Equity 100,000" in telegram.handle(conn, 111, "/pnl", NOW)
    assert "No open positions." in telegram.handle(conn, 111, "/positions", NOW)


def test_the_daily_summary_comes_once_after_the_close_and_not_before(env):
    conn, (a, _), _ = env
    link(conn, a, 111)
    sent = []
    send = lambda c, t: sent.append((c, t)) or True  # noqa: E731
    assert (
        telegram.daily_summary(conn, send, datetime(2026, 11, 23, 9, 50, tzinfo=UTC)) == 0
    )  # 15:20 IST: session still open
    assert (
        telegram.daily_summary(conn, send, datetime(2026, 11, 23, 10, 30, tzinfo=UTC)) == 1
    )  # 16:00 IST
    assert (
        telegram.daily_summary(conn, send, datetime(2026, 11, 23, 11, 0, tzinfo=UTC)) == 0
    )  # already sent today
    assert (
        telegram.daily_summary(conn, send, datetime(2026, 11, 22, 11, 0, tzinfo=UTC)) == 0
    )  # a Sunday
    assert sent[0][0] == 111 and sent[0][1].startswith("Today (paper): Equity 100,000")


def test_the_webhook_needs_the_secret_and_answers_a_start_message(
    env, pg_url, tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from tests.support.portal import make_app, settings

    conn, (a, _), _ = env
    monkeypatch.setenv("ALGO_TELEGRAM_WEBHOOK_SECRET", "s3cret")
    app = make_app(pg_url, tmp_path, portal=settings(SimClock(NOW)))
    sent = []
    app.state.telegram_send = lambda c, t: sent.append((c, t)) or True
    c = TestClient(app)
    raw = telegram.start_link(conn, a, NOW)
    update = {"message": {"chat": {"id": 555, "type": "private"}, "text": f"/start {raw}"}}
    assert c.post("/api/telegram/webhook", json=update).status_code == 403  # no secret
    assert (
        c.post(
            "/api/telegram/webhook",
            json=update,
            headers={"x-telegram-bot-api-secret-token": "wrong"},
        ).status_code
        == 403
    )
    assert telegram.linked_user(conn, 555) is None
    ok = c.post(
        "/api/telegram/webhook", json=update, headers={"x-telegram-bot-api-secret-token": "s3cret"}
    )
    assert ok.status_code == 200 and telegram.linked_user(conn, 555)[0] == a
    assert sent[0][0] == 555 and "Connected as User 1" in sent[0][1]
    group = {"message": {"chat": {"id": 9, "type": "group"}, "text": "/status"}}
    c.post(
        "/api/telegram/webhook", json=group, headers={"x-telegram-bot-api-secret-token": "s3cret"}
    )
    assert len(sent) == 1  # groups are ignored
