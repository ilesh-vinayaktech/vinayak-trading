"""The signed-in user's own Telegram link (connect link, status, disconnect) and the public webhook that only Telegram's secret opens."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from algo.core.clock import SimClock
from algo.data.store.migrate import migrate
from algo.portal import telegram
from tests.support.portal import add_user, make_app, settings, sign_in
from tests.support.research_lock import anchor_open_lock

pytestmark = pytest.mark.integration
START = datetime(2026, 11, 23, 5, 0, tzinfo=UTC)
SECRET = "s3cret-from-setWebhook"


@pytest.fixture
def env(conn, pg_url, tmp_path, monkeypatch):
    migrate(conn)
    anchor_open_lock(conn)
    clock = SimClock(START)
    monkeypatch.delenv("ALGO_TELEGRAM_BOT", raising=False)
    monkeypatch.setenv("ALGO_TELEGRAM_WEBHOOK_SECRET", SECRET)
    app = make_app(pg_url, tmp_path, portal=settings(clock))
    uid = add_user(conn, clock, "TRADER", "jane@example.com")
    return conn, app, clock, uid, sign_in(app, "jane@example.com")


def test_every_route_but_the_webhook_needs_a_signed_in_person(env):
    _, app, *_ = env
    anon = TestClient(app)
    assert anon.get("/api/telegram").status_code in (401, 403)
    assert anon.post("/api/telegram/link").status_code in (401, 403)
    assert anon.delete("/api/telegram").status_code in (401, 403)


def test_status_says_whether_the_bot_is_set_up_and_whether_this_person_is_linked(env, monkeypatch):
    conn, _, _, uid, c = env
    assert c.get("/api/telegram").json() == {"enabled": False, "linked": False}
    monkeypatch.setenv("ALGO_TELEGRAM_BOT", "@TradingBot")
    assert c.get("/api/telegram").json() == {"enabled": True, "linked": False}
    telegram.claim(conn, telegram.start_link(conn, uid, START), 4242, START)
    assert c.get("/api/telegram").json() == {"enabled": True, "linked": True}


def test_a_connect_link_needs_the_bot_and_carries_a_token_that_links_one_chat(env, monkeypatch):
    conn, _, _, uid, c = env
    assert c.post("/api/telegram/link").status_code == 503  # not set up on this server
    monkeypatch.setenv("ALGO_TELEGRAM_BOT", "@TradingBot")
    url = c.post("/api/telegram/link").json()["url"]
    parsed = urlparse(url)
    assert (parsed.netloc, parsed.path) == ("t.me", "/TradingBot")  # the @ is dropped
    token = parse_qs(parsed.query)["start"][0]
    assert telegram.claim(conn, token, 777, START) == uid


def test_disconnecting_unlinks_and_is_audited_only_when_there_was_a_link(env):
    conn, _, _, uid, c = env
    assert c.delete("/api/telegram").json() == {"linked": False}
    assert (
        conn.execute("SELECT count(*) FROM portal_audit WHERE action='telegram.unlink'").fetchone()[
            0
        ]
        == 0
    )  # nothing to undo, nothing to record
    telegram.claim(conn, telegram.start_link(conn, uid, START), 4242, START)
    assert c.delete("/api/telegram").json() == {"linked": False}
    assert telegram.is_linked(conn, uid) is False
    assert (
        conn.execute("SELECT count(*) FROM portal_audit WHERE action='telegram.unlink'").fetchone()[
            0
        ]
        == 1
    )


def test_the_webhook_refuses_a_missing_or_wrong_secret_and_does_nothing(env):
    conn, app, *_ = env
    sent = []
    app.state.telegram_send = lambda chat, text, buttons=None: sent.append((chat, text)) or True
    app.state.telegram_api = lambda *a, **k: {"ok": True}
    anon = TestClient(app)
    update = {"message": {"chat": {"id": 1, "type": "private"}, "text": "/start whatever"}}
    assert anon.post("/api/telegram/webhook", json=update).status_code == 403
    assert (
        anon.post(
            "/api/telegram/webhook",
            json=update,
            headers={"x-telegram-bot-api-secret-token": "wrong"},
        ).status_code
        == 403
    )
    assert sent == []


def test_the_webhook_with_no_secret_configured_refuses_everyone(env, monkeypatch):
    _, app, *_ = env
    monkeypatch.setenv("ALGO_TELEGRAM_WEBHOOK_SECRET", "")
    assert (
        TestClient(app)
        .post("/api/telegram/webhook", json={}, headers={"x-telegram-bot-api-secret-token": ""})
        .status_code
        == 403
    )  # an empty secret must never match an empty header


def test_the_webhook_with_the_secret_links_the_chat_from_a_start_message_and_replies(env):
    conn, app, _, uid, c = env
    sent = []
    app.state.telegram_send = lambda chat, text, buttons=None: sent.append((chat, text)) or True
    app.state.telegram_api = lambda *a, **k: {"ok": True}
    raw = telegram.start_link(conn, uid, START)
    update = {"message": {"chat": {"id": 555, "type": "private"}, "text": f"/start {raw}"}}
    r = TestClient(app).post(
        "/api/telegram/webhook", json=update, headers={"x-telegram-bot-api-secret-token": SECRET}
    )
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert telegram.is_linked(conn, uid) and sent and sent[0][0] == 555
    # a group chat, or anything that is not an update object, is accepted and ignored
    assert TestClient(app).post(
        "/api/telegram/webhook", json=[1, 2], headers={"x-telegram-bot-api-secret-token": SECRET}
    ).json() == {"ok": True}
