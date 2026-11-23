from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.paper import book
from algo.portal import telegram
from tests.support.bt import put_bars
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
    assert telegram.sweep(conn, lambda c, t, m=None: sent.append((c, t)) or True, NOW) == 1
    assert [c for c, _ in sent] == [111] and "BUY 10 AAA" in sent[0][1]  # never user B's chat
    assert telegram.sweep(conn, lambda c, t, m=None: True, NOW) == 0  # not repeated


def test_an_unlinked_user_gets_nothing_and_a_failed_send_is_retried(env):
    conn, (a, b), iid = env
    link(conn, a, 111)
    order(conn, a, iid)
    order(conn, b, iid)  # b never linked
    assert telegram.sweep(conn, lambda c, t, m=None: False, NOW) == 0  # Telegram down
    assert telegram.sweep(conn, lambda c, t, m=None: True, NOW) == 1


def test_orders_before_the_link_and_old_ones_are_not_sent(env):
    conn, (a, _), iid = env
    order(conn, a, iid, at=NOW - timedelta(hours=1))
    link(conn, a, 111)
    order(conn, a, iid, "FILLED", at=NOW - timedelta(days=3))
    assert telegram.sweep(conn, lambda c, t, m=None: True, NOW) == 0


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
    send = lambda c, t, m=None: sent.append((c, t)) or True  # noqa: E731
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
    assert telegram.sweep_alerts(conn, lambda c, t, m=None: sent.append((c, t)) or True, NOW) == 1
    assert sent[0][0] == 111 and "rights issue" in sent[0][1]


def test_live_account_orders_are_marked_live(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    conn.execute("UPDATE paper_account SET mode='LIVE' WHERE user_id=%s", (a,))
    order(conn, a, iid)
    sent = []
    telegram.sweep(conn, lambda c, t, m=None: sent.append(t) or True, NOW)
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
    send = lambda c, t, m=None: sent.append((c, t)) or True  # noqa: E731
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
    app.state.telegram_send = lambda c, t, m=None: sent.append((c, t)) or True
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


def test_a_proposed_order_comes_with_approve_and_reject_buttons_and_a_filled_one_does_not(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    pending, filled = order(conn, a, iid), order(conn, a, iid, "FILLED")
    sent = []
    telegram.sweep(conn, lambda c, t, m=None: sent.append((t, m)) or True, NOW)
    by_text = {t.split(":")[0]: m for t, m in sent}
    buttons = [b["callback_data"] for row in by_text["Proposed"]["inline_keyboard"] for b in row]
    assert buttons == [f"ap:{pending}", f"rj:{pending}"]
    assert by_text["Filled"] is None and filled


def update(chat, data, qid="q1", mid=7):
    msg = {"chat": {"id": chat, "type": "private"}, "message_id": mid}
    return {"callback_query": {"id": qid, "from": {"id": chat}, "message": msg, "data": data}}


def test_tapping_a_button_decides_for_the_owner_only_audits_it_and_clears_the_buttons(env):
    conn, (a, b), iid = env
    link(conn, a, 111)
    link(conn, b, 222)
    oid = order(conn, a, iid)
    sent, calls = [], []

    def api(method, payload, timeout=20):
        calls.append((method, payload))
        return {"ok": True}

    def tap(chat, data):
        telegram.process_update(
            conn, update(chat, data), lambda c, t, m=None: sent.append((c, t)) or True, NOW, api
        )

    def status():
        return conn.execute("SELECT status FROM paper_order WHERE order_id=%s", (oid,)).fetchone()[
            0
        ]

    tap(222, f"ap:{oid}")  # someone else's chat
    assert status() == "PENDING" and "No such order" in sent[-1][1]
    tap(111, f"rj:{oid}")
    assert status() == "REJECTED" and sent[-1] == (111, "BUY 10 AAA: rejected.")
    assert (
        "answerCallbackQuery",
        {"callback_query_id": "q1", "text": "BUY 10 AAA: rejected."},
    ) in calls
    assert any(
        m == "editMessageReplyMarkup" and p["reply_markup"] == {"inline_keyboard": []}
        for m, p in calls
    )
    row = conn.execute(
        "SELECT actor_user_id FROM portal_audit WHERE action='paper.order_rejected' AND target_id=%s",
        (str(oid),),
    ).fetchone()
    assert row[0] == a
    tap(111, f"ap:{oid}")  # a second tap, or a stale button
    assert "already rejected" in sent[-1][1]
    tap(111, "ap:not-a-uuid")
    assert sent[-1][1] == "Unknown button."


def test_approving_from_the_chat_runs_the_same_risk_and_order_path_as_the_portal(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    oid = order(conn, a, iid)
    sent = []
    telegram.process_update(
        conn, update(111, f"ap:{oid}"), lambda c, t, m=None: sent.append(t) or True, NOW
    )
    status = conn.execute("SELECT status FROM paper_order WHERE order_id=%s", (oid,)).fetchone()[0]
    assert (status, sent[-1]) in {
        ("APPROVED", "BUY 10 AAA: approved."),
        ("FILLED", "BUY 10 AAA: approved."),
    }
    live = order(conn, a, iid)
    conn.execute("UPDATE paper_account SET mode='LIVE' WHERE user_id=%s", (a,))
    telegram.process_update(
        conn, update(111, f"ap:{live}"), lambda c, t, m=None: sent.append(t) or True, NOW
    )
    assert "in the portal" in sent[-1]  # a real-money order is never approved from a chat


def msg(chat, text):
    return {"message": {"chat": {"id": chat, "type": "private"}, "text": text}}


def test_quote_gives_the_live_price_or_the_last_close_and_says_when_it_knows_nothing(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    assert "Usage: /quote" in telegram.handle(conn, 111, "/quote", NOW)
    assert "No instrument ZZZ" in telegram.handle(conn, 111, "/quote zzz", NOW)
    assert "No price yet" in telegram.handle(conn, 111, "/quote AAA", NOW)
    put_bars(conn, iid, {date(2026, 11, 19): D(100), date(2026, 11, 20): D(102)})
    last_close = telegram.handle(conn, 111, "/quote aaa", NOW)  # case does not matter
    assert "AAA" in last_close and "102.00" in last_close and "close" in last_close
    conn.execute(
        "INSERT INTO live_quote (instrument_id, ltp, prev_close, day_high, day_low, updated_at) VALUES (%s,105,102,106,101,%s)",
        (iid, NOW),
    )
    live = telegram.handle(conn, 111, "/quote AAA", NOW)
    assert (
        "105.00" in live
        and "+2.9%" in live
        and "101.00" in live
        and "106.00" in live
        and "10:30 IST" in live
    )


def test_orders_lists_each_waiting_order_with_buttons_and_counts_todays_fills(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    sent = []
    send = lambda c, t, m=None: sent.append((t, m)) or True  # noqa: E731
    telegram.process_update(conn, msg(111, "/orders"), send, NOW)
    assert sent == [("No orders are waiting for you. Filled today: 0.", None)]
    p1, p2 = order(conn, a, iid), order(conn, a, iid)
    order(conn, a, iid, "FILLED")
    order(conn, a, iid, at=NOW - timedelta(days=3))  # expired long ago: not waiting
    sent.clear()
    telegram.process_update(conn, msg(111, "/orders"), send, NOW)
    waiting = [(t, m) for t, m in sent if m]
    assert len(waiting) == 2 and all(t.startswith("Proposed: BUY 10 AAA") for t, _ in waiting)
    assert {b["callback_data"] for _, m in waiting for b in m["inline_keyboard"][0]} == {
        f"{x}:{o}" for o in (p1, p2) for x in ("ap", "rj")
    }
    assert sent[-1] == ("2 orders are waiting for you. Filled today: 1.", None)


def test_signals_lists_the_latest_days_top_rise_odds_and_says_when_there_are_none(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    assert "No rise odds yet" in telegram.handle(conn, 111, "/signals", NOW)
    conn.execute(
        "INSERT INTO rise_odds_model (version, horizon, train_end, trained_at, n_rows, features, payload, sha256, kind)"
        " VALUES ('v', 5, %s, %s, 1, '{}', '{}', 'x', 'rel')",
        (date(2026, 11, 1), NOW),
    )
    conn.execute(
        "INSERT INTO rise_odds (day, instrument_id, horizon, prob, pct, model_version, kind) VALUES (%s,%s,5,0.62,99.5,'v','rel')",
        (date(2026, 11, 20), iid),
    )
    out = telegram.handle(conn, 111, "/signals", NOW)
    assert "20 Nov" in out and "1. AAA 62%" in out and "not a promise" in out


def test_health_is_for_the_operator_chat_only_and_reports_feed_kite_jobs_and_disk(env, monkeypatch):
    conn, (a, b), _ = env
    link(conn, a, 111)
    link(conn, b, 222)
    monkeypatch.setenv("ALGO_TELEGRAM_CHAT", "111")
    assert "operator" in telegram.handle(conn, 222, "/health", NOW)
    conn.execute(
        "INSERT INTO feed_status (feed_id, state, detail, subscribed, last_tick_at, last_bar_at, ticks_total, bars_total, bad_frames, late_ticks, updated_at)"
        " VALUES (1,'CONNECTED','ok',2601,%s,%s,10,5,0,0,%s)",
        (NOW - timedelta(seconds=30), NOW - timedelta(seconds=70), NOW),
    )
    conn.execute(
        "INSERT INTO job_run (job, started_at, finished_at, status, attempts, detail) VALUES ('news-feed', %s, %s, 'failed', 3, 'boom')",
        (NOW - timedelta(hours=1), NOW - timedelta(hours=1)),
    )
    conn.execute(
        "INSERT INTO job_run (job, started_at, finished_at, status, attempts, detail) VALUES ('old-job', %s, %s, 'failed', 3, 'x')",
        (NOW - timedelta(days=3), NOW - timedelta(days=3)),
    )
    out = telegram.handle(conn, 111, "/health", NOW)
    assert "Feed: CONNECTED, 2601 instruments, last tick 30 s ago, last bar 1 min ago" in out
    assert "Kite: not connected" in out
    assert "Jobs: 1 failed in the last 24 h (news-feed)" in out  # the 3-day-old failure is not news
    assert "Disk:" in out and "free" in out


def seed_overnight(conn):
    for sym, rows in (
        ("SP500", [(date(2026, 11, 19), 100.0), (date(2026, 11, 20), 101.0)]),
        ("NASDAQ", [(date(2026, 11, 19), 200.0), (date(2026, 11, 20), 202.0)]),
        ("GIFT0845", [(date(2026, 11, 23), 25_800.0)]),
    ):
        for d, c in rows:
            conn.execute(
                "INSERT INTO global_daily (symbol, day, close, source, ingested_at) VALUES (%s,%s,%s,'t',%s)",
                (sym, d, c, NOW),
            )
    conn.execute(
        "INSERT INTO index_bar_1d (exchange, symbol, trade_date, open, high, low, close, token, ingested_at)"
        " VALUES ('NSE','NIFTY 50',%s,25000,25100,24900,25_000,1,%s)",
        (date(2026, 11, 20), NOW),
    )


def test_the_morning_brief_goes_once_a_trading_morning_after_08_58_with_overnight_and_waiting_orders(
    env, monkeypatch
):
    conn, (a, b), iid = env
    link(conn, a, 111)
    link(conn, b, 222)
    monkeypatch.setenv("ALGO_TELEGRAM_CHAT", "111")
    seed_overnight(conn)
    order(conn, a, iid)
    sent = []
    send = lambda c, t, m=None: sent.append((c, t)) or True  # noqa: E731

    def ist(h, m, day=23):
        return datetime(2026, 11, day, h, m, tzinfo=UTC) - timedelta(hours=5, minutes=30)

    assert telegram.morning_brief(conn, send, ist(8, 50)) == 0  # too early
    assert telegram.morning_brief(conn, send, ist(8, 58, day=22)) == 0  # a Sunday
    assert telegram.morning_brief(conn, send, ist(8, 58)) == 2
    assert telegram.morning_brief(conn, send, ist(9, 30)) == 0  # once a day
    mine = dict(sent)[111]
    assert "Mon 23 Nov" in mine and "S&P 500 +1.0%" in mine and "Nasdaq +1.0%" in mine
    assert "GIFT Nifty at 08:45: +3.2%" in mine  # 25,800 against the 25,000 close
    assert (
        "Orders waiting for you: 1" in mine and "Kite: not connected" in mine
    )  # the operator also gets the Kite line
    theirs = dict(sent)[222]
    assert "Orders waiting for you: 0" in theirs and "Kite:" not in theirs


def test_the_morning_brief_says_when_gift_nifty_is_not_in_yet(env):
    conn, (a, _), _ = env
    link(conn, a, 111)
    sent = []
    telegram.morning_brief(
        conn, lambda c, t, m=None: sent.append(t) or True, NOW - timedelta(hours=1, minutes=30)
    )
    assert "GIFT Nifty 08:45 reading is not in yet" in sent[0] and "S&P" not in sent[0]


def test_the_evening_summary_adds_todays_orders_and_the_nifty_move(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    order(conn, a, iid)
    order(conn, a, iid, "FILLED")
    conn.execute(
        "INSERT INTO index_live_quote (token, exchange, symbol, ltp, prev_close, updated_at) VALUES (1,'NSE','NIFTY 50',25_250,25_000,%s)",
        (NOW,),
    )
    sent = []
    telegram.daily_summary(
        conn,
        lambda c, t, m=None: sent.append(t) or True,
        datetime(2026, 11, 23, 10, 30, tzinfo=UTC),
    )
    assert sent[0].startswith("Today (paper): Equity 100,000")
    assert (
        "Orders today: 2 proposed, 1 filled." in sent[0]
        and "Nifty 50: 25,250.00 (+1.0%)." in sent[0]
    )


def test_watch_adds_lists_with_prices_and_unwatch_removes(env):
    conn, (a, _), iid = env
    link(conn, a, 111)

    def say(text):
        return telegram.handle(conn, 111, text, NOW)

    assert "empty" in say("/watch") and "/watch SYMBOL" in say("/watch")
    conn.execute(
        "INSERT INTO live_quote (instrument_id, ltp, prev_close, updated_at) VALUES (%s,102,100,%s)",
        (iid, NOW),
    )
    assert say("/watch aaa") == "Added AAA at 102.00. You watch 1 stock."
    assert say("/watch AAA") == "AAA is already on your watchlist."
    assert say("/watch aaa zzz") == "AAA is already on your watchlist.\nNo listed stock ZZZ."
    assert say("/watch ").startswith("Your watchlist (1):")
    conn.execute("UPDATE live_quote SET ltp=110")
    assert "AAA 110.00 (+10.0% today, +7.8% since added at 102.00)" in say("/watch")
    assert say("/unwatch") == "Usage: /unwatch SYMBOL, for example /unwatch RELIANCE."
    assert say("/unwatch aaa") == "Removed AAA from your watchlist."
    assert say("/unwatch AAA") == "AAA is not on your watchlist."
    assert "empty" in say("/watch")


def test_a_full_watchlist_is_refused_in_the_chat_too(env, monkeypatch):
    from algo.portal import watchlist

    conn, (a, _), iid = env
    link(conn, a, 111)
    monkeypatch.setattr(watchlist, "MAX_WATCHED", 0)
    assert telegram.handle(conn, 111, "/watch AAA", NOW) == "The watchlist holds at most 0 stocks."


def headline(conn, n, tone=0.6, at=NOW, symbols="{AAA}"):
    conn.execute(
        "INSERT INTO news_item (item_id, source, title, summary, url, published_at, first_seen_at, sentiment, hits, symbols, laya_sentiment)"
        " VALUES (%s,'src',%s,'','u',%s,%s,%s,1,%s,%s)",
        (f"n{n}", f"Headline {n}", at, at, tone, symbols, tone),
    )


def watching(conn, user, *symbols):
    from algo.portal import watchlist

    for s in symbols:
        watchlist.add(conn, user, s, NOW)


def test_the_first_look_at_a_watched_stock_is_silent_and_a_change_after_it_is_told_once(env):
    conn, (a, _), _ = env
    link(conn, a, 111)
    headline(conn, 1)
    watching(conn, a, "AAA")
    sent = []
    send = lambda c, t, m=None: sent.append((c, t)) or True  # noqa: E731
    assert telegram.sweep_notes(conn, send, NOW) == 0  # the baseline: the notes it already has
    assert telegram.sweep_notes(conn, send, NOW + timedelta(minutes=5)) == 0  # nothing changed
    headline(conn, 2, at=NOW + timedelta(minutes=6))
    assert telegram.sweep_notes(conn, send, NOW + timedelta(minutes=10)) == 1
    chat, text = sent[0]
    assert chat == 111 and text.startswith("AAA notes changed:")
    assert "2 headlines, mostly positive" in text and "Latest: Headline 2" in text
    assert (
        "1 headline" not in text
    )  # the same kind of note moving on is one change, not "new" and "gone"
    assert telegram.sweep_notes(conn, send, NOW + timedelta(minutes=15)) == 0  # told once


def test_a_note_that_goes_away_is_told_and_alerts_are_spaced_out(env):
    conn, (a, _), _ = env
    link(conn, a, 111)
    watching(conn, a, "AAA")
    sent = []
    send = lambda c, t, m=None: sent.append(t) or True  # noqa: E731
    telegram.sweep_notes(conn, send, NOW)  # baseline: no notes
    headline(conn, 1, tone=0.6, at=NOW + timedelta(minutes=1))
    assert telegram.sweep_notes(conn, send, NOW + timedelta(minutes=5)) == 1
    headline(conn, 2, tone=-0.7, at=NOW + timedelta(minutes=6))
    headline(conn, 3, tone=-0.7, at=NOW + timedelta(minutes=7))
    assert (
        telegram.sweep_notes(conn, send, NOW + timedelta(minutes=10)) == 0
    )  # under 30 minutes since the last alert: held back
    assert (
        telegram.sweep_notes(conn, send, NOW + timedelta(minutes=36)) == 1
    )  # then the whole change goes out as one message
    assert "3 headlines, mostly negative" in sent[-1]
    conn.execute("DELETE FROM news_item")
    assert telegram.sweep_notes(conn, send, NOW + timedelta(minutes=90)) == 1
    assert "No longer: 3 headlines, mostly negative" in sent[-1]


def test_a_failed_send_is_retried_and_leaving_the_watchlist_forgets_what_was_seen(env):
    from algo.portal import watchlist

    conn, (a, _), iid = env
    link(conn, a, 111)
    watching(conn, a, "AAA")
    telegram.sweep_notes(conn, lambda c, t, m=None: True, NOW)
    headline(conn, 1, at=NOW + timedelta(minutes=1))
    assert (
        telegram.sweep_notes(conn, lambda c, t, m=None: False, NOW + timedelta(minutes=5)) == 0
    )  # Telegram down
    sent = []
    assert (
        telegram.sweep_notes(
            conn, lambda c, t, m=None: sent.append(t) or True, NOW + timedelta(minutes=10)
        )
        == 1
    )
    watchlist.remove_symbol(conn, a, "AAA")
    telegram.sweep_notes(conn, lambda c, t, m=None: True, NOW + timedelta(minutes=15))
    assert conn.execute("SELECT count(*) FROM telegram_note_seen").fetchone()[0] == 0
    watching(conn, a, "AAA")
    headline(conn, 2, at=NOW + timedelta(minutes=16))
    sent.clear()
    assert (
        telegram.sweep_notes(
            conn, lambda c, t, m=None: sent.append(t) or True, NOW + timedelta(minutes=60)
        )
        == 0
    )  # a fresh baseline, not a flood
    assert sent == []


def test_only_the_owner_of_the_watchlist_hears_about_it(env):
    conn, (a, b), _ = env
    link(conn, a, 111)
    link(conn, b, 222)
    watching(conn, a, "AAA")
    telegram.sweep_notes(conn, lambda c, t, m=None: True, NOW)
    headline(conn, 1, at=NOW + timedelta(minutes=1))
    sent = []
    telegram.sweep_notes(
        conn, lambda c, t, m=None: sent.append(c) or True, NOW + timedelta(minutes=5)
    )
    assert sent == [111]


def test_a_note_has_an_identity_that_ignores_drifting_numbers_for_levels_but_not_for_events():
    from algo.market.notes import Note

    rsi72, rsi73 = (
        Note("overbought", "warn", "Overbought (RSI 72)", 5),
        Note("overbought", "warn", "Overbought (RSI 73)", 5),
    )
    assert telegram.note_identity(rsi72) == telegram.note_identity(rsi73)
    assert telegram.note_identity(rsi72) != telegram.note_identity(
        Note("overbought", "bad", "x", 5)
    )
    assert telegram.note_identity(Note("news", "good", "2 headlines", 3)) != telegram.note_identity(
        Note("news", "good", "3 headlines", 3)
    )


KITE_DATA = __import__("pathlib").Path(__file__).resolve().parents[1] / "data" / "kite_portfolio"
CCC_POSITION = {
    "data": {
        "day": [],
        "net": [
            {
                "tradingsymbol": "CCC",
                "exchange": "NSE",
                "product": "MIS",
                "quantity": -5,
                "average_price": 10,
                "last_price": 9,
                "pnl": 5,
            }
        ],
    }
}


def kite_answers(monkeypatch, status=200):
    """Kite's three read-only account answers (recorded shapes, made-up values) with one intraday position added; `status` replaces them all."""
    import json

    def http(method, url, headers, data=None, **kw):
        if status != 200:
            return status, b"{}"
        name = url.split("kite.trade")[1]
        if name == "/portfolio/positions":
            return 200, json.dumps(CCC_POSITION).encode()
        return 200, (
            KITE_DATA
            / {"/portfolio/holdings": "holdings.json", "/user/margins": "margins.json"}[name]
        ).read_bytes()

    monkeypatch.setattr(telegram, "kite_http", http)


def connect_kite(conn, user, monkeypatch):
    import base64
    import json
    from urllib.parse import parse_qs, unquote, urlparse

    from algo.portal import kite_vault
    from algo.portal.crypto import KeyRing

    monkeypatch.setenv("ALGO_VAULT_KEYS", "v1:" + base64.b64encode(b"k" * 32).decode())
    monkeypatch.setenv("ALGO_VAULT_CURRENT", "v1")
    ring = KeyRing.from_env(
        {
            "ALGO_VAULT_KEYS": "v1:" + base64.b64encode(b"k" * 32).decode(),
            "ALGO_VAULT_CURRENT": "v1",
        }
    )
    kite_vault.save_credentials(
        conn, ring, user_id=user, api_key="abcd1234efgh5678", api_secret="zyxw9876vuts5432", now=NOW
    )
    login = kite_vault.begin_connect(conn, ring, user_id=user, now=NOW)
    state = unquote(parse_qs(urlparse(login).query)["redirect_params"][0]).removeprefix("state=")

    def exchange(*a, **k):
        return 200, json.dumps(
            {"status": "success", "data": {"access_token": "TOKEN", "user_id": "AB1234"}}
        ).encode()

    kite_vault.complete_connect(
        conn, ring, exchange, user_id=user, request_token="REQ", state=state, now=NOW
    )


def with_live_account(conn, user, iid):
    book.create_account(
        conn,
        user,
        strategy_id="s",
        params={},
        initial_cash=D(100_000),
        started_on=date(2026, 11, 2),
        now=NOW,
        mode="LIVE",
    )
    book.record_fill(
        conn,
        book.account_key(user, "LIVE"),
        day=date(2026, 11, 20),
        side="BUY",
        iid=iid,
        qty=D(40),
        price=D(200),
        commission=D(0),
        charges=[],
        ref="f1",
        now=NOW,
        enforce=False,
    )


def test_positions_show_paper_the_platforms_live_fills_and_everything_at_zerodha_manual_shares_too(
    env, monkeypatch
):
    conn, (a, _), iid = env
    link(conn, a, 111)
    with_live_account(conn, a, iid)
    connect_kite(conn, a, monkeypatch)
    kite_answers(monkeypatch)
    out = telegram.handle(conn, 111, "/positions", NOW)
    assert "Paper: No open positions." in out
    assert "Live (the platform's own fills): AAA: 40 @ 200.00" in out
    assert "Zerodha holdings (everything in the account, read just now):" in out
    assert (
        "AAA 100 @ 200.50, now 200.50 (+0) [platform 40, manual 60]" in out
    )  # 40 of the 100 are the platform's; the rest were bought by hand
    assert "BBB 15 @ 50.25, now 50.25 (+0) [manual]" in out  # settled 10 plus 5 not settled yet
    assert "Zerodha positions today:" in out and "CCC MIS -5 @ 10.00, now 9.00 (+5)" in out


def test_pnl_adds_the_real_account_and_does_not_count_the_platforms_live_fills_twice(
    env, monkeypatch
):
    conn, (a, _), iid = env
    link(conn, a, 111)
    with_live_account(conn, a, iid)
    connect_kite(conn, a, monkeypatch)
    kite_answers(monkeypatch)
    out = telegram.handle(conn, 111, "/pnl", NOW)
    assert "Paper: Equity 100,000" in out and "Live: Equity 100,000" in out
    assert (
        "Zerodha (the real account, manual shares included): holdings worth Rs 20,804, unrealised P&L +0, today's positions P&L +5, cash Rs 1,234.50."
        in out
    )
    assert "already inside the Zerodha figures" in out


def test_a_missing_or_ended_zerodha_session_is_said_and_the_platforms_own_books_still_show(
    env, monkeypatch
):
    conn, (a, _), iid = env
    link(conn, a, 111)
    monkeypatch.setenv(
        "ALGO_VAULT_KEYS", "v1:" + __import__("base64").b64encode(b"k" * 32).decode()
    )
    monkeypatch.setenv("ALGO_VAULT_CURRENT", "v1")
    out = telegram.handle(conn, 111, "/positions", NOW)
    assert "Paper: No open positions." in out and "Zerodha: not connected" in out
    connect_kite(conn, a, monkeypatch)
    kite_answers(monkeypatch, status=403)
    out = telegram.handle(conn, 111, "/pnl", NOW)
    assert "Paper: Equity 100,000" in out and "Zerodha: the session ended" in out
    kite_answers(monkeypatch, status=0)
    assert "Zerodha did not answer" in telegram.handle(conn, 111, "/positions", NOW)


def test_a_long_reply_is_split_into_messages_telegram_accepts():
    text = "\n".join(f"line {n} " + "x" * 50 for n in range(300))
    parts = telegram.message_chunks(text)
    assert len(parts) > 1 and all(len(p) <= 4000 for p in parts)
    assert "\n".join(parts) == text


def test_the_operator_chats_are_the_linked_chats_of_every_active_admin_without_any_setting(
    env, monkeypatch
):
    conn, (trader, _), _ = env
    clock = SimClock(NOW)
    boss = add_user(conn, clock, "ADMIN", "boss@example.com")
    second = add_user(conn, clock, "ADMIN", "second@example.com")
    gone = add_user(conn, clock, "ADMIN", "gone@example.com")
    add_user(conn, clock, "ADMIN", "unlinked@example.com")
    link(conn, trader, 111)  # a trader's chat is never an operator chat
    link(conn, boss, 900)
    link(conn, second, 901)
    link(conn, gone, 902)
    conn.execute("UPDATE portal_user SET status='SUSPENDED' WHERE user_id=%s", (gone,))
    monkeypatch.delenv("ALGO_TELEGRAM_CHAT", raising=False)
    assert telegram.operator_chats(conn) == [
        900,
        901,
    ]  # an admin who left, or never linked, is not there
    assert telegram.is_operator(conn, 900) and telegram.is_operator(conn, 901)
    assert not telegram.is_operator(conn, 111) and not telegram.is_operator(conn, 902)


def test_a_chat_set_by_hand_is_an_extra_but_the_bots_own_id_never_is(env, monkeypatch):
    """2026-11-23: ALGO_TELEGRAM_CHAT held the bot's own id (the number at the front of its token) and every job alert was refused."""
    conn, (trader, _), _ = env
    boss = add_user(conn, SimClock(NOW), "ADMIN", "boss@example.com")
    link(conn, boss, 900)
    monkeypatch.setenv("ALGO_TELEGRAM_TOKEN", "777000:AAEXAMPLE")
    monkeypatch.setenv("ALGO_TELEGRAM_CHAT", "555")
    assert telegram.operator_chats(conn) == [900, 555]
    monkeypatch.setenv("ALGO_TELEGRAM_CHAT", "900")
    assert telegram.operator_chats(conn) == [900]  # the same chat twice is one
    monkeypatch.setenv("ALGO_TELEGRAM_CHAT", "777000")
    assert telegram.operator_chats(conn) == [900]  # the bot itself is not a person
    monkeypatch.setenv("ALGO_TELEGRAM_CHAT", "not-a-number")
    assert telegram.operator_chats(conn) == [900]


def test_health_works_for_a_linked_admin_and_not_for_anyone_else_with_no_setting(env, monkeypatch):
    conn, (trader, _), _ = env
    boss = add_user(conn, SimClock(NOW), "ADMIN", "boss@example.com")
    link(conn, boss, 900)
    link(conn, trader, 111)
    monkeypatch.delenv("ALGO_TELEGRAM_CHAT", raising=False)
    assert "operator" in telegram.handle(conn, 111, "/health", NOW)
    assert "operator" not in telegram.handle(conn, 900, "/health", NOW)


def test_the_job_alert_goes_to_each_admin_found_in_the_database(env, monkeypatch, pg_url):
    from algo.jobs import runner

    conn, _, _ = env
    boss = add_user(conn, SimClock(NOW), "ADMIN", "boss@example.com")
    second = add_user(conn, SimClock(NOW), "ADMIN", "second@example.com")
    link(conn, boss, 900)
    link(conn, second, 901)
    monkeypatch.delenv("ALGO_TELEGRAM_CHAT", raising=False)
    seen = []

    class R:
        def read(self):
            return b""

    monkeypatch.setattr(
        runner.urllib.request, "urlopen", lambda req, timeout: seen.append(req.data) or R()
    )
    runner.telegram_alert({"ALGO_TELEGRAM_TOKEN": "t", "ALGO_DB_URL": pg_url})("job failed")
    assert sorted(__import__("json").loads(d)["chat_id"] for d in seen) == ["900", "901"]


def test_each_waiting_order_message_says_how_big_it_is_and_warns_when_it_crosses_a_limit(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    small = order(
        conn, a, iid
    )  # 10 shares at the helper's reference price of 100: Rs 1,000 of a Rs 1 lakh account
    sent = []
    send = lambda c, t, m=None: sent.append((t, m)) or True  # noqa: E731
    telegram.process_update(conn, msg(111, "/orders"), send, NOW)
    text = next(t for t, m in sent if m)
    assert (
        text.startswith("Proposed: BUY 10 AAA")
        and "1.0% of the account" in text
        and "⚠" not in text
    )
    conn.execute(
        "UPDATE paper_order SET qty=900 WHERE order_id=%s", (small,)
    )  # Rs 90,000: 90% of the account
    sent.clear()
    telegram.process_update(conn, msg(111, "/orders"), send, NOW)
    text = next(t for t, m in sent if m)
    assert (
        "90.0% of the account" in text
        and "⚠" in text
        and "AAA would be 90.0% of the account" in text
    )


def test_an_order_message_is_still_sent_when_its_impact_cannot_be_worked_out(env, monkeypatch):
    from algo.paper import pending_impact

    conn, (a, _), iid = env
    link(conn, a, 111)
    order(conn, a, iid)
    monkeypatch.setattr(pending_impact, "for_pending", lambda *args, **kw: 1 / 0)
    sent = []
    telegram.process_update(
        conn, msg(111, "/orders"), lambda c, t, m=None: sent.append((t, m)) or True, NOW
    )
    assert any(
        t.startswith("Proposed: BUY 10 AAA") and m for t, m in sent
    )  # the order still reaches the person who must answer it


def _name_strategy(
    conn, key, *, config_name=None, definition_name=None, strategy_id="trend_pullback"
):
    import json
    import uuid

    cfg = None
    if config_name:
        cfg = uuid.uuid4()
        conn.execute(
            "INSERT INTO strategy_config (config_id, owner_user_id, name, strategy_id, universe, max_instruments, timeframe, params, created_at)"
            " SELECT %s, owner_user_id, %s, %s, 'nifty100', 50, '1D', '{}'::jsonb, %s FROM paper_account WHERE user_id=%s",
            (cfg, config_name, strategy_id, NOW, key),
        )
    conn.execute(
        "UPDATE paper_account SET strategy_id=%s, config_id=%s, definition=%s WHERE user_id=%s",
        (strategy_id, cfg, json.dumps({"name": definition_name}) if definition_name else None, key),
    )


def test_every_order_message_names_the_strategy_that_proposed_it(env):
    """The message used to say only 'Proposed: BUY 1 RADICO near 4631.2': with several strategies running, which one wanted it?"""
    conn, (a, _), iid = env
    link(conn, a, 111)
    order(conn, a, iid)
    sent = []
    send = lambda c, t, m=None: sent.append(t) or True  # noqa: E731

    def first_line():
        sent.clear()
        telegram.process_update(conn, msg(111, "/orders"), send, NOW)
        return next(t for t in sent if t.startswith("Proposed")).splitlines()[0]

    _name_strategy(
        conn,
        a,
        config_name="Momentum 12-1 daily",
        definition_name="ignored when a saved strategy has a name",
        strategy_id="dsl",
    )
    assert (
        first_line()
        == "Proposed: BUY 10 AAA near 100 (Momentum 12-1 daily). Approve or reject it below."
    )
    _name_strategy(
        conn, a, definition_name="MOMENTUM_12M_M v1 2016-2022 stop2 fixed", strategy_id="dsl"
    )
    assert (
        first_line()
        == "Proposed: BUY 10 AAA near 100 (MOMENTUM_12M_M v1 2016-2022 stop2 fixed). Approve or reject it below."
    )
    _name_strategy(conn, a)  # nothing but the id: shown as words
    assert (
        first_line()
        == "Proposed: BUY 10 AAA near 100 (Trend pullback). Approve or reject it below."
    )
    _name_strategy(conn, a, config_name="X" * 60)  # the longest a saved name can be
    assert "(" + "X" * 39 + "…)" in first_line()  # a long name is cut, the message stays short


def test_the_announcements_of_new_filled_and_failed_orders_name_it_too(env):
    conn, (a, _), iid = env
    link(conn, a, 111)
    _name_strategy(conn, a, config_name="Rise tilt")
    order(conn, a, iid)
    order(conn, a, iid, "FILLED")
    sent = []
    telegram.sweep(conn, lambda c, t, m=None: sent.append(t) or True, NOW)
    assert any(t.startswith("Proposed: BUY 10 AAA near 100 (Rise tilt).") for t in sent)
    assert any(t.startswith("Filled: BUY 10 AAA at 101 (Rise tilt).") for t in sent)
