# ruff: noqa: E501
"""Telegram for portal users: one chat per user, linked from the portal, alerts only about the user's own accounts.

Linking: the signed-in user asks for a link (`start_link`), opens `t.me/<bot>?start=<token>` and taps Start; the bot hands the token
and the chat id to `claim`, which spends the token and stores the chat. A chat that is not linked is never answered with data.
Alerts (`sweep`) are read from `paper_order` for accounts the user owns and recorded in `telegram_sent`, so each event goes out once."""

from __future__ import annotations

import functools
import json
import logging
import os
import shutil
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from algo.data import global_markets
from algo.data.providers.kite_session import urllib_http
from algo.execution.broker import BrokerError
from algo.execution.kite_account import Account, HoldingRow, KiteAccount, KiteSessionExpired
from algo.live import market_calendar
from algo.market import stock_notes
from algo.market.notes import Note
from algo.paper import book, orders, pending_impact, strategy_name
from algo.portal import audit, kite_vault, stock_card, tokens, watchlist
from algo.portal.crypto import KeyRing, VaultError

logger = logging.getLogger(__name__)

Send = Callable[..., bool]  # (chat id, text, optional inline buttons) -> Telegram accepted it
RECENT = timedelta(days=1)  # never flood a chat with old history after a long outage

# what the bot can do: the Telegram menu (setMyCommands), the help text and the buttons all come from here
COMMANDS_MENU = (
    {"command": "orders", "description": "Orders waiting for you, with Approve / Reject buttons"},
    {"command": "quote", "description": "Price of a share, for example /quote RELIANCE"},
    {"command": "signals", "description": "Today's top rise-odds picks"},
    {"command": "watch", "description": "Your watchlist; /watch RELIANCE adds a stock"},
    {"command": "unwatch", "description": "Remove a stock: /unwatch RELIANCE"},
    {"command": "status", "description": "Orders waiting for your approval"},
    {"command": "pnl", "description": "Profit and loss of your accounts"},
    {"command": "positions", "description": "Your open positions"},
    {"command": "help", "description": "What this bot can do"},
    {"command": "stop", "description": "Disconnect Telegram and stop alerts"},
)
HELP = "What I can do:\n" + "\n".join(
    f"/{c['command']} - {c['description']}" for c in COMMANDS_MENU
)
KEYBOARD = {  # buttons under the message box: a tap sends the command as text
    "keyboard": [
        [{"text": "/orders"}, {"text": "/status"}],
        [{"text": "/pnl"}, {"text": "/positions"}],
        [{"text": "/signals"}, {"text": "/watch"}],
        [{"text": "/help"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}


def order_buttons(order_id: Any) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "Approve", "callback_data": f"ap:{order_id}"},
                {"text": "Reject", "callback_data": f"rj:{order_id}"},
            ]
        ]
    }


def start_link(conn: psycopg.Connection, user_id: UUID, now: datetime) -> str:
    return tokens.issue(conn, user_id, "TELEGRAM", now)


def claim(conn: psycopg.Connection, raw: str, chat_id: int, now: datetime) -> UUID | None:
    """Link the chat to the token's user; the chat moves if it was linked to someone else. None for a bad or used token."""
    user_id = tokens.consume(conn, raw, "TELEGRAM", now)
    if user_id is None:
        return None
    conn.execute("DELETE FROM telegram_link WHERE chat_id=%s", (chat_id,))
    conn.execute(
        "INSERT INTO telegram_link (user_id, chat_id, linked_at) VALUES (%s,%s,%s) ON CONFLICT (user_id) DO UPDATE SET chat_id=EXCLUDED.chat_id, linked_at=EXCLUDED.linked_at",
        (user_id, chat_id, now),
    )
    return user_id


def unlink(
    conn: psycopg.Connection, *, user_id: UUID | None = None, chat_id: int | None = None
) -> bool:
    row = conn.execute(
        "DELETE FROM telegram_link WHERE user_id=%s OR chat_id=%s RETURNING user_id",
        (user_id, chat_id),
    ).fetchone()
    return row is not None


def linked_user(conn: psycopg.Connection, chat_id: int) -> tuple[UUID, str] | None:
    row = conn.execute(
        "SELECT u.user_id, u.display_name FROM telegram_link l JOIN portal_user u USING (user_id) WHERE l.chat_id=%s",
        (chat_id,),
    ).fetchone()
    return None if row is None else (UUID(str(row[0])), str(row[1]))


def operator_chats(conn: psycopg.Connection, env: Mapping[str, str] | None = None) -> list[int]:
    """Where operator alerts go and who may use /health: the linked chat of every ACTIVE admin (a new admin is one automatically, a suspended one stops), plus ALGO_TELEGRAM_CHAT if it is set
    to a real chat. That setting once held the bot's own id (the number at the front of its token), which Telegram refuses, so that value is ignored."""
    env = os.environ if env is None else env
    rows = conn.execute(
        "SELECT t.chat_id FROM telegram_link t JOIN portal_user u USING (user_id) WHERE u.role='ADMIN' AND u.status='ACTIVE' ORDER BY u.created_at, t.chat_id"
    ).fetchall()
    chats = [int(r[0]) for r in rows]
    extra = env.get("ALGO_TELEGRAM_CHAT", "").strip()
    own_id = env.get("ALGO_TELEGRAM_TOKEN", "").split(":")[0]
    if extra.lstrip("-").isdigit() and extra != own_id and int(extra) not in chats:
        chats.append(int(extra))
    return chats


def is_operator(conn: psycopg.Connection, chat_id: int) -> bool:
    return int(chat_id) in operator_chats(conn)


def is_linked(conn: psycopg.Connection, user_id: UUID) -> bool:
    return (
        conn.execute("SELECT 1 FROM telegram_link WHERE user_id=%s", (user_id,)).fetchone()
        is not None
    )


_strategy_name = strategy_name.display  # one wording for the portal and for Telegram


def _line(
    status: str,
    symbol: str,
    side: str,
    qty: Any,
    ref: Any,
    fill: Any,
    failure: str | None,
    mode: str = "PAPER",
    strategy: str | None = None,
    reason: str | None = None,
) -> str:
    n = f"{'[LIVE] ' if mode == 'LIVE' else ''}{side} {qty:f} {symbol}"
    by = f" ({strategy})" if strategy else ""
    if status == "PENDING":
        how = "Approve it in the portal." if mode == "LIVE" else "Approve or reject it below."
        why = (
            f" Your {reason}." if reason and reason.startswith("manual exit") else ""
        )  # the rule the owner wrote, with the numbers that tripped it
        return f"Proposed: {n} near {ref:f}{by}.{why} {how}"
    if status == "FILLED":
        return f"Filled: {n} at {fill:f}{by}."
    return f"Order not filled: {n}{by}. {failure or ''}".strip()


def sweep(conn: psycopg.Connection, send: Send, now: datetime) -> int:
    """Send each new proposed, filled or failed order of a linked user's accounts to that user's chat only; returns how many went out."""
    rows = conn.execute(
        "SELECT o.order_id, o.status, l.chat_id, i.symbol, o.side, o.qty, o.ref_price, o.fill_price, o.failure, a.mode, c.name, a.definition->>'name', a.strategy_id, o.reason"
        " FROM paper_order o JOIN paper_account a ON a.user_id = o.user_id LEFT JOIN strategy_config c ON c.config_id = a.config_id"
        " JOIN telegram_link l ON l.user_id = a.owner_user_id JOIN instrument i ON i.instrument_id = o.instrument_id"
        " WHERE o.status IN ('PENDING','FILLED','FAILED') AND COALESCE(o.filled_at, o.created_at) >= GREATEST(l.linked_at, %s)"
        " AND NOT EXISTS (SELECT 1 FROM telegram_sent s WHERE s.ref = o.order_id::text || ':' || o.status)"
        " ORDER BY o.created_at",
        (now - RECENT,),
    ).fetchall()
    sent = 0
    for (
        order_id,
        status,
        chat,
        symbol,
        side,
        qty,
        ref,
        fill,
        failure,
        mode,
        cfg,
        definition,
        strategy_id,
        reason,
    ) in rows:
        text = _line(
            status,
            symbol,
            side,
            qty,
            ref,
            fill,
            failure,
            mode,
            _strategy_name(cfg, definition, strategy_id),
            reason,
        )
        buttons = order_buttons(order_id) if status == "PENDING" and mode != "LIVE" else None
        if send(chat, text, buttons) if buttons else send(chat, text):
            conn.execute(
                "INSERT INTO telegram_sent (ref, sent_at) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                (f"{order_id}:{status}", now),
            )
            sent += 1
    return sent


def _once(
    conn: psycopg.Connection, send: Send, chat: int, ref: str, text: str, now: datetime
) -> int:
    """Send `text` to the chat unless `ref` already went out; recorded only after Telegram accepted it."""
    if conn.execute("SELECT 1 FROM telegram_sent WHERE ref=%s", (ref,)).fetchone() or not send(
        chat, text
    ):
        return 0
    conn.execute(
        "INSERT INTO telegram_sent (ref, sent_at) VALUES (%s,%s) ON CONFLICT DO NOTHING", (ref, now)
    )
    return 1


def sweep_alerts(conn: psycopg.Connection, send: Send, now: datetime) -> int:
    """Kill-switch changes (to everyone it affects), accounts that stopped for a person to look at (to their owner) and fired price alerts (to their writer)."""
    sent = 0
    for ev_id, scope, mode, reason, chat in conn.execute(
        "SELECT k.id, k.scope, k.mode, k.reason, l.chat_id FROM kill_switch_event k CROSS JOIN telegram_link l"
        " WHERE k.ts >= GREATEST(l.linked_at, %s) AND (k.scope IS NULL OR EXISTS"
        " (SELECT 1 FROM paper_account a WHERE a.owner_user_id = l.user_id AND a.strategy_id = k.scope))",
        (now - RECENT,),
    ).fetchall():
        what = "Trading is back to normal" if mode == "RUNNING" else f"Kill switch {mode}"
        where = "" if scope is None else f" for {scope}"
        sent += _once(conn, send, chat, f"ks:{ev_id}:{chat}", f"{what}{where}. {reason}", now)
    for account, mode, attention, chat in conn.execute(
        "SELECT a.user_id, a.mode, a.attention, l.chat_id FROM paper_account a JOIN telegram_link l ON l.user_id = a.owner_user_id"
        " WHERE a.attention IS NOT NULL"
    ).fetchall():
        key = f"att:{account}:{hash_text(attention)}"
        sent += _once(
            conn,
            send,
            chat,
            key,
            f"Your {mode.lower()} account is paused and needs a look: {attention}",
            now,
        )
    for alert_id, symbol, why, at, chat in conn.execute(
        "SELECT a.alert_id, i.symbol, a.trigger_detail, a.triggered_at, l.chat_id FROM price_alert a JOIN telegram_link l USING (user_id)"
        " JOIN instrument i USING (instrument_id) WHERE a.status='TRIGGERED' AND a.triggered_at >= GREATEST(l.linked_at, %s)",
        (now - RECENT,),
    ).fetchall():
        sent += _once(
            conn,
            send,
            chat,
            f"pa:{alert_id}:{at.isoformat()}",
            f"Price alert {symbol}: {why}.",
            now,
        )  # the firing time is part of the key: a re-armed alert is told again
    return sent


def hash_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()[:12]


def account_text(conn: psycopg.Connection, key: Any, now: datetime) -> tuple[str, str]:
    """(profit and loss line, positions block) of one account, valued at the last daily close, or at cost where there is none."""
    ledger = book.load(conn, key)
    held = ledger.quantities()
    prices: dict[int, Decimal] = dict(
        conn.execute(
            "SELECT DISTINCT ON (instrument_id) instrument_id, close FROM bar_1d WHERE instrument_id = ANY(%s) AND ts <= %s ORDER BY instrument_id, ts DESC",
            (list(held), now),
        ).fetchall()
    )
    names: dict[int, str] = dict(
        conn.execute(
            "SELECT instrument_id, symbol FROM instrument WHERE instrument_id = ANY(%s)",
            (list(held),),
        ).fetchall()
    )
    marks = {i: prices.get(i, ledger.cost_basis(i) / q) for i, q in held.items()}
    pnl = ledger.pnl(marks)
    head = f"Equity {ledger.equity(marks):,.0f}, cash {ledger.cash:,.0f}. P&L: realised {pnl.realized:,.0f}, unrealised {pnl.unrealized:,.0f}, fees {pnl.fees:,.0f}, net {pnl.net:,.0f}."
    rows = [
        f"{names[i]}: {q:f} @ {ledger.cost_basis(i) / q:,.2f}, now {marks[i]:,.2f} ({q * marks[i] - ledger.cost_basis(i):+,.0f})"
        for i, q in sorted(held.items(), key=lambda kv: names[kv[0]])
    ]
    return head, "\n".join(rows) or "No open positions."


kite_http: Callable[..., tuple[int, bytes]] = functools.partial(
    urllib_http, timeout=15.0
)  # the bot must not wait a minute on Kite; tests replace it


def real_account(
    conn: psycopg.Connection, user_id: Any, now: datetime
) -> tuple[Account | None, str]:
    """(the person's real Zerodha account read just now, or None and a plain sentence saying why not). Read only: nothing here can place an order."""
    try:
        creds = kite_vault.user_credentials(
            conn, KeyRing.from_env(os.environ), user_id=user_id, now=now
        )
    except VaultError:
        return None, "Zerodha: the key vault is not set up on this server."
    if creds is None:
        return (
            None,
            "Zerodha: not connected (or today's login has ended). Connect on the console's Kite page.",
        )
    try:
        return KiteAccount(creds[0], creds[1], kite_http).read(), ""
    except KiteSessionExpired:
        return None, "Zerodha: the session ended. Connect again on the console's Kite page."
    except BrokerError as e:
        return None, f"Zerodha did not answer: {e}."


def platform_live_quantities(conn: psycopg.Connection, owner: Any) -> dict[str, int]:
    """Shares by symbol that the platform itself bought on this person's LIVE account (its own fills); the rest of what Zerodha holds was bought by hand."""
    out: dict[str, int] = {}
    for key, mode in _owned(conn, owner):
        if mode != "LIVE":
            continue
        held = book.load(conn, key).quantities()
        names: dict[int, str] = dict(
            conn.execute(
                "SELECT instrument_id, symbol FROM instrument WHERE instrument_id = ANY(%s)",
                (list(held),),
            ).fetchall()
        )
        for i, q in held.items():
            out[names[i]] = out.get(names[i], 0) + int(q)
    return out


def holding_line(h: HoldingRow, platform_qty: int) -> str:
    own = min(platform_qty, h.total)
    who = f"platform {own}, manual {h.total - own}" if own > 0 else "manual"
    return f"{h.symbol} {h.total} @ {h.average_price:,.2f}, now {h.last_price:,.2f} ({h.pnl:+,.0f}) [{who}]"


def zerodha_positions_text(acct: Account, platform: dict[str, int]) -> str:
    lines = ["Zerodha holdings (everything in the account, read just now):"]
    lines += [
        holding_line(h, platform.get(h.symbol, 0))
        for h in sorted(acct.holdings, key=lambda h: h.symbol)
    ] or ["No holdings."]
    today = [p for p in acct.positions if p.quantity != 0 or p.pnl != 0]
    if today:
        lines.append("Zerodha positions today:")
        lines += [
            f"{p.symbol} {p.product} {p.quantity:+d} @ {p.average_price:,.2f}, now {p.last_price:,.2f} ({p.pnl:+,.0f})"
            for p in sorted(today, key=lambda p: p.symbol)
        ]
    return "\n".join(lines)


def zerodha_pnl_text(acct: Account, has_live_ledger: bool) -> str:
    value = sum((h.last_price * h.total for h in acct.holdings), Decimal(0))
    held_pnl = sum((h.pnl for h in acct.holdings), Decimal(0))
    day_pnl = sum((p.pnl for p in acct.positions), Decimal(0))
    text = (
        f"Zerodha (the real account, manual shares included): holdings worth Rs {value:,.0f}, unrealised P&L {held_pnl:+,.0f}, "
        f"today's positions P&L {day_pnl:+,.0f}, cash Rs {acct.cash:,.2f}."
    )
    if has_live_ledger:
        text += " The Live line is the platform's own fills and is already inside the Zerodha figures, so the two are not added."
    return text


def message_chunks(text: str, limit: int = 4000) -> list[str]:
    """Split a long reply at line ends into pieces Telegram accepts (its limit is 4,096 characters)."""
    parts: list[str] = []
    cur: list[str] = []
    size = 0
    for line in text.split("\n"):
        if cur and size + len(line) + 1 > limit:
            parts.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    parts.append("\n".join(cur))
    return parts


def _owned(conn: psycopg.Connection, user_id: Any) -> list[tuple[Any, str]]:
    return [
        (r[0], r[1])
        for r in conn.execute(
            "SELECT user_id, mode FROM paper_account WHERE owner_user_id=%s ORDER BY mode",
            (user_id,),
        ).fetchall()
    ]


def daily_summary(conn: psycopg.Connection, send: Send, now: datetime) -> int:
    """After a session day's close (15 minutes later), one summary per linked user per account, once a day."""
    day = now.astimezone(market_calendar.IST).date()
    windows = market_calendar.windows_for(conn, day)
    if not windows or now < max(end for _, end in windows) + timedelta(minutes=15):
        return 0
    sent = 0
    for user_id, chat in conn.execute("SELECT user_id, chat_id FROM telegram_link").fetchall():
        for key, mode in _owned(conn, user_id):
            head, rows = account_text(conn, key, now)
            sent += _once(
                conn,
                send,
                chat,
                f"sum:{key}:{day}",
                f"Today ({mode.lower()}): {head}\n{rows}{_evening_extras(conn, key, day, now)}",
                now,
            )
    return sent


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.1f}%"


def morning_brief(conn: psycopg.Connection, send: Send, now: datetime) -> int:
    """On a trading day, once between 08:58 and 12:00 IST (after GIFT Nifty's 08:45 reading is in): what happened overnight and how many
    orders wait for each linked user; the operator chat also gets the Kite session line. Sent once per chat per day."""
    ist = now.astimezone(market_calendar.IST)
    day = ist.date()
    if not market_calendar.windows_for(conn, day) or not (
        ist.replace(hour=8, minute=58, second=0, microsecond=0)
        <= ist
        < ist.replace(hour=12, minute=0, second=0, microsecond=0)
    ):
        return 0
    us = {
        name: global_markets.last_session_return(global_markets.series(conn, sym), day)
        for name, sym in (("S&P 500", "SP500"), ("Nasdaq", "NASDAQ"), ("US VIX", "VIXUS"))
    }
    gift = dict(global_markets.series(conn, global_markets.GIFT)).get(day)
    prev = conn.execute(
        "SELECT close FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 50' AND trade_date < %s ORDER BY trade_date DESC LIMIT 1",
        (day,),
    ).fetchone()
    head = [f"Good morning. Market brief for {day:%a %d %b}."]
    if any(v is not None for v in us.values()):
        head.append(
            "Overnight: "
            + ", ".join(f"{k} {_pct(v)}" for k, v in us.items() if v is not None)
            + "."
        )
    head.append(
        f"GIFT Nifty at 08:45: {_pct(100.0 * (gift / float(prev[0]) - 1))} against Nifty's last close."
        if gift is not None and prev
        else "GIFT Nifty 08:45 reading is not in yet."
    )
    sent = 0
    operators = set(operator_chats(conn))
    for user_id, chat in conn.execute("SELECT user_id, chat_id FROM telegram_link").fetchall():
        waiting = conn.execute(
            "SELECT count(*) FROM paper_order o JOIN paper_account a ON a.user_id = o.user_id WHERE a.owner_user_id=%s AND o.status='PENDING' AND o.expires_at > %s",
            (user_id, now),
        ).fetchone()
        lines = [
            *head,
            f"Orders waiting for you: {waiting[0] if waiting else 0}. Tap /orders to decide.",
        ]
        if int(chat) in operators:
            lines.append(_kite_line(conn, now))
        sent += _once(conn, send, chat, f"brief:{chat}:{day}", "\n".join(lines), now)
    return sent


def _evening_extras(conn: psycopg.Connection, key: Any, day: Any, now: datetime) -> str:
    counts = conn.execute(
        "SELECT count(*) FILTER (WHERE (created_at AT TIME ZONE 'Asia/Kolkata')::date = %s),"
        " count(*) FILTER (WHERE status='FILLED' AND (filled_at AT TIME ZONE 'Asia/Kolkata')::date = %s) FROM paper_order WHERE user_id=%s",
        (day, day, key),
    ).fetchone()
    proposed, filled = counts if counts else (0, 0)
    out = f"\nOrders today: {proposed} proposed, {filled} filled."
    q = conn.execute(
        "SELECT ltp, prev_close, updated_at FROM index_live_quote WHERE exchange='NSE' AND symbol='NIFTY 50'"
    ).fetchone()
    if q and q[1] and q[2].astimezone(market_calendar.IST).date() == day:
        out += f" Nifty 50: {q[0]:,.2f} ({q[0] / q[1] - 1:+.1%})."
    return out


EVENT_NOTES = {
    "news",
    "action",
    "deal",
    "insider",
}  # notes that ARE an event: a new headline, deal or filing is a change in itself
NOTE_ALERT_GAP = timedelta(
    minutes=30
)  # a stock is not alerted more often than this: notes that flap around a level arrive as one message
NOTE_MARK = {"good": "▲", "bad": "▼", "warn": "⚠", "info": "•"}


def note_identity(n: Note) -> str:
    """What makes two notes 'the same': a level note (support, breakout, RSI, range) by its kind and tone, so a drifting number is not a change;
    an event note (headlines, deals, insider filings, corporate actions) also by its text, so one more headline is."""
    return f"{n.kind}|{n.tone}" + (f"|{n.text}" if n.kind in EVENT_NOTES else "")


def sweep_notes(conn: psycopg.Connection, send: Send, now: datetime) -> int:
    """Tell each linked chat when the Notes of a stock on that user's watchlist change. The first look at a stock only records its notes
    (adding a stock never floods the chat); after that one message per stock lists what is new and what is gone, no more often than
    NOTE_ALERT_GAP, and only once Telegram has accepted it (a failed send is tried again)."""
    pairs = conn.execute(
        "SELECT l.chat_id, w.instrument_id, i.symbol FROM telegram_link l JOIN watchlist w ON w.user_id = l.user_id JOIN instrument i ON i.instrument_id = w.instrument_id"
    ).fetchall()
    conn.execute(
        "DELETE FROM telegram_note_seen s WHERE NOT EXISTS (SELECT 1 FROM telegram_link l JOIN watchlist w ON w.user_id = l.user_id"
        " WHERE l.chat_id = s.chat_id AND w.instrument_id = s.instrument_id)"
    )
    ids = sorted({iid for _, iid, _ in pairs})
    notes: dict[int, list[Note]] = {}
    for k in range(0, len(ids), stock_notes.MAX_IDS):
        notes.update(stock_notes.notes_for(conn, ids[k : k + stock_notes.MAX_IDS], now))
    sent = 0
    for chat, iid, symbol in pairs:
        current = {note_identity(n): n for n in sorted(notes.get(iid, []), key=lambda n: n.rank)}
        row = conn.execute(
            "SELECT seen, alerted_at FROM telegram_note_seen WHERE chat_id=%s AND instrument_id=%s",
            (chat, iid),
        ).fetchone()
        texts = {k: n.text for k, n in current.items()}
        if row is None:
            conn.execute(
                "INSERT INTO telegram_note_seen (chat_id, instrument_id, seen, checked_at) VALUES (%s,%s,%s,%s)",
                (chat, iid, Jsonb(texts), now),
            )
            continue
        seen, alerted = row
        added = [n for k, n in current.items() if k not in seen]
        added_kinds = {n.kind for n in added}
        gone = [
            t for k, t in seen.items() if k not in current and k.split("|")[0] not in added_kinds
        ]
        if not added and not gone:
            conn.execute(
                "UPDATE telegram_note_seen SET checked_at=%s WHERE chat_id=%s AND instrument_id=%s",
                (now, chat, iid),
            )
            continue
        if alerted is not None and now - alerted < NOTE_ALERT_GAP:
            continue
        lines = [f"{symbol} notes changed:"]
        for n in added:
            lines.append(
                f"{NOTE_MARK.get(n.tone, '•')} {n.text}"
                + (f" - {n.detail[:140]}" if n.detail else "")
            )
        lines.extend(f"No longer: {t}" for t in gone)
        if send(chat, "\n".join(lines)):
            conn.execute(
                "UPDATE telegram_note_seen SET seen=%s, alerted_at=%s, checked_at=%s WHERE chat_id=%s AND instrument_id=%s",
                (Jsonb(texts), now, now, chat, iid),
            )
            sent += 1
    return sent


def make_api(token: str) -> Callable[[str, dict[str, Any], int], dict[str, Any]]:
    """The Telegram Bot API as a function (method, payload, timeout) -> response; a failure returns {"ok": False}."""

    def call(method: str, payload: dict[str, Any], timeout: int = 20) -> dict[str, Any]:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/{method}",
            json.dumps(payload).encode(),
            {"Content-Type": "application/json"},
        )
        try:
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read())  # type: ignore[no-any-return]  # noqa: S310 (fixed https URL)
        except (OSError, ValueError):  # the token never goes into a message
            return {"ok": False}

    return call


def sender(token: str) -> Send:
    """A `Send` that posts to the Bot API; False when Telegram refuses or cannot be reached."""
    api = make_api(token)
    return lambda chat, text, buttons=None: bool(
        api(
            "sendMessage", {"chat_id": chat, "text": text, "reply_markup": buttons or KEYBOARD}, 20
        ).get("ok")
    )


def signals_text(conn: psycopg.Connection) -> str:
    day = conn.execute("SELECT max(day) FROM rise_odds WHERE kind='rel' AND horizon=5").fetchone()
    if day is None or day[0] is None:
        return "No rise odds yet."
    rows = conn.execute(
        "SELECT i.symbol, r.prob FROM rise_odds r JOIN instrument i USING (instrument_id) WHERE r.day=%s AND r.kind='rel' AND r.horizon=5 ORDER BY r.prob DESC LIMIT 5",
        (day[0],),
    ).fetchall()
    lines = "\n".join(f"{n}. {sym} {prob:.0%}" for n, (sym, prob) in enumerate(rows, 1))
    return (
        f"Rise odds for {day[0]:%d %b} (chance to beat the market over 5 trading days), top {len(rows)}:\n{lines}\n"
        "A ranking, not a promise: in past tests the top 1% beat the market about 57% of the time."
    )


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:] + "."


def watch_text(conn: psycopg.Connection, user_id: Any, symbols: list[str], now: datetime) -> str:
    """`/watch SYMBOL...` adds each stock (one reply line per symbol); `/watch` alone lists the watchlist with today's move and the move since it was added."""
    if symbols:
        out = []
        for sym in symbols:
            try:
                name, price, new = watchlist.add(conn, user_id, sym, now)
            except watchlist.WatchError as e:
                out.append(_sentence(str(e)))
                continue
            out.append(
                f"Added {name}"
                + (f" at {price:,.2f}" if price is not None else "")
                + f". You watch {len(watchlist.items(conn, user_id))} stock{'s' if len(watchlist.items(conn, user_id)) != 1 else ''}."
                if new
                else f"{name} is already on your watchlist."
            )
        return "\n".join(out)
    rows = watchlist.items(conn, user_id)
    if not rows:
        return (
            "Your watchlist is empty. Add a stock with /watch SYMBOL, for example /watch RELIANCE."
        )
    lines = [f"Your watchlist ({len(rows)}):"]
    for iid, sym, _name, _at, added in rows:
        q = conn.execute(
            "SELECT ltp, prev_close FROM live_quote WHERE instrument_id=%s", (iid,)
        ).fetchone()
        last, prev = (q[0], q[1]) if q else (None, None)
        if last is None:
            bar = conn.execute(
                "SELECT close FROM bar_1d WHERE instrument_id=%s ORDER BY ts DESC LIMIT 1", (iid,)
            ).fetchone()
            last = bar[0] if bar else None
        if last is None:
            lines.append(f"{sym} no price yet")
            continue
        parts = []
        if prev:
            parts.append(f"{last / prev - 1:+.1%} today")
        if added:
            parts.append(f"{last / added - 1:+.1%} since added at {added:,.2f}")
        lines.append(f"{sym} {last:,.2f}" + (f" ({', '.join(parts)})" if parts else ""))
    lines.append("/quote SYMBOL gives the full card. /unwatch SYMBOL removes a stock.")
    return "\n".join(lines)


def _impact_line(i: dict[str, Any]) -> str:
    """One short line about an order's size, risk and cost, and a warning line for each limit it crosses."""
    bits = []
    if i["pct_of_equity"] is not None:
        bits.append(f"{i['pct_of_equity']:.1f}% of the account")
    if i["risk_pct_of_equity"] is not None:
        bits.append(f"loses {i['risk_pct_of_equity']:.1f}% if the stop is hit")
    if i["round_trip_pct"] is not None:
        bits.append(f"cost {i['round_trip_pct']:.2f}%")
    if i["industry"] and i["industry_pct_after"] is not None:
        bits.append(f"{i['industry']} {i['industry_pct_after']:.0f}% after")
    text = " · ".join(bits)
    return text + "".join(f"\n⚠ {w}" for w in i["warnings"])


def send_orders(
    conn: psycopg.Connection, send: Send, chat: int, user_id: Any, now: datetime
) -> None:
    """One message per order waiting for this user (with Approve / Reject unless it is a real-money order), then a count. Each carries a line on its size, risk and cost; if that cannot be worked out the order is sent without it."""
    rows = conn.execute(
        "SELECT o.order_id, i.symbol, o.side, o.qty, o.ref_price, a.mode, o.user_id, c.name, a.definition->>'name', a.strategy_id, o.reason"
        " FROM paper_order o JOIN paper_account a ON a.user_id = o.user_id LEFT JOIN strategy_config c ON c.config_id = a.config_id"
        " JOIN instrument i ON i.instrument_id = o.instrument_id WHERE a.owner_user_id=%s AND o.status='PENDING' AND o.expires_at > %s ORDER BY o.created_at",
        (user_id, now),
    ).fetchall()
    impacts: dict[str, dict[str, Any]] = {}
    for key in {r[6] for r in rows}:
        try:
            impacts.update(pending_impact.for_pending(conn, key, now))
        except Exception:  # noqa: BLE001  an order must reach the person who has to answer it
            logger.warning("order impact for telegram failed", exc_info=True)
    for oid, symbol, side, qty, ref, mode, _, cfg, definition, strategy_id, reason in rows:
        line = _line(
            "PENDING",
            symbol,
            side,
            qty,
            ref,
            None,
            None,
            mode,
            _strategy_name(cfg, definition, strategy_id),
            reason,
        )
        if str(oid) in impacts:
            line += "\n" + _impact_line(impacts[str(oid)])
        send(chat, line, order_buttons(oid) if mode != "LIVE" else None)
    day = now.astimezone(market_calendar.IST).date()
    filled = conn.execute(
        "SELECT count(*) FROM paper_order o JOIN paper_account a ON a.user_id = o.user_id WHERE a.owner_user_id=%s AND o.status='FILLED'"
        " AND (o.filled_at AT TIME ZONE 'Asia/Kolkata')::date = %s",
        (user_id, day),
    ).fetchone()
    n = len(rows)
    waiting = (
        "No orders are waiting for you"
        if n == 0
        else f"{n} order{' is' if n == 1 else 's are'} waiting for you"
    )
    send(chat, f"{waiting}. Filled today: {filled[0] if filled else 0}.")


def _ago(now: datetime, t: datetime | None) -> str:
    if t is None:
        return "never"
    secs = int((now - t).total_seconds())
    return (
        f"{secs} s ago"
        if secs < 60
        else f"{secs // 60} min ago"
        if secs < 3600
        else f"{secs // 3600} h ago"
    )


def _kite_line(conn: psycopg.Connection, now: datetime) -> str:
    k = conn.execute(
        "SELECT token_expires_at FROM portal_kite_connection WHERE is_system AND access_token_enc IS NOT NULL"
    ).fetchone()
    if k is None:
        return "Kite: not connected. Connect on the console's Kite page."
    if k[0] <= now:
        return "Kite: token expired. Connect again on the console's Kite page."
    return f"Kite: connected until {k[0].astimezone(market_calendar.IST):%d %b %H:%M} IST."


def health_text(conn: psycopg.Connection, now: datetime) -> str:
    """The operator's one-screen view: live feed, Kite session, jobs whose latest run failed, processes, studies, disk and memory."""
    out = []
    f = conn.execute(
        "SELECT state, subscribed, last_tick_at, last_bar_at FROM feed_status WHERE feed_id=1"
    ).fetchone()
    out.append(
        "Feed: no status yet."
        if f is None
        else f"Feed: {f[0]}, {f[1]} instruments, last tick {_ago(now, f[2])}, last bar {_ago(now, f[3])}."
    )
    out.append(_kite_line(conn, now))
    failed = [
        r[0]
        for r in conn.execute(
            "SELECT job FROM (SELECT DISTINCT ON (job) job, status FROM job_run WHERE started_at > %s ORDER BY job, started_at DESC) x"
            " WHERE status='failed' ORDER BY job",
            (now - timedelta(hours=24),),
        ).fetchall()
    ]
    out.append(
        f"Jobs: {len(failed)} failed in the last 24 h ({', '.join(failed)})"
        if failed
        else "Jobs: none failed in the last 24 h."
    )
    procs = conn.execute(
        "SELECT process, state, beat_at FROM process_heartbeat ORDER BY process"
    ).fetchall()
    if procs:
        out.append(
            "Processes: " + ", ".join(f"{p} {st} ({_ago(now, at)})" for p, st, at in procs) + "."
        )
    studies: dict[str, int] = dict(
        conn.execute(
            "SELECT status, count(*) FROM study_run WHERE status IN ('RUNNING','QUEUED') GROUP BY status"
        ).fetchall()
    )
    out.append(f"Studies: {studies.get('RUNNING', 0)} running, {studies.get('QUEUED', 0)} queued.")
    du = shutil.disk_usage(".")
    out.append(f"Disk: {du.free / 1e9:,.0f} GB free of {du.total / 1e9:,.0f} GB.")
    try:
        mem = {
            ln.split(":")[0]: int(ln.split()[1])
            for ln in open("/proc/meminfo").read().splitlines()  # noqa: SIM115
        }
        out.append(
            f"Memory: {mem['MemAvailable'] / 1e6:.1f} GB available, swap {(mem['SwapTotal'] - mem['SwapFree']) / 1e6:.1f} GB used."
        )
    except (OSError, KeyError, ValueError):  # not Linux: leave memory out
        pass
    return "\n".join(out)


def decide(conn: psycopg.Connection, chat_id: int, data: str, now: datetime) -> str:
    """A tap on Approve or Reject: the same `orders` path (risk checks, paper OMS) and audit as the portal; the reply says what happened.
    Only the account's owner can decide, and a real-money (LIVE) order is never decided from a chat."""
    who = linked_user(conn, chat_id)
    if who is None:
        return "This chat is not connected."
    action, _, raw = data.partition(":")
    try:
        oid = UUID(raw)
    except ValueError:
        return "Unknown button."
    if action not in ("ap", "rj"):
        return "Unknown button."
    row = conn.execute(
        "SELECT o.user_id, a.mode, i.symbol, o.side, o.qty FROM paper_order o JOIN paper_account a ON a.user_id = o.user_id"
        " JOIN instrument i ON i.instrument_id = o.instrument_id WHERE o.order_id=%s AND a.owner_user_id=%s",
        (oid, who[0]),
    ).fetchone()
    if row is None:
        return "No such order."
    key, mode, symbol, side, qty = row
    if mode == "LIVE":
        return "Real-money orders are approved in the portal, not here."
    verb = "approved" if action == "ap" else "rejected"
    try:
        (orders.approve if action == "ap" else orders.reject)(conn, oid, user_id=key, now=now)
    except orders.OrderError as e:
        return f"Not done: {e}."
    audit.record(
        conn,
        now=now,
        action=f"paper.order_{verb}",
        actor_user_id=who[0],
        actor_label=f"{who[1]} (telegram)",
        target_type="paper_order",
        target_id=str(oid),
    )
    return f"{side} {qty:f} {symbol}: {verb}."


def process_update(
    conn: psycopg.Connection,
    update: dict[str, Any],
    send: Send,
    now: datetime,
    api: Callable[..., dict[str, Any]] | None = None,
) -> None:
    """One Telegram update (from a webhook or from polling): a private text message gets the reply `handle` gives; a button tap is decided
    by `decide`, answered, and its buttons removed (so a second tap cannot repeat it)."""
    tap = update.get("callback_query")
    if tap:
        msg = tap.get("message") or {}
        chat = msg.get("chat") or {}
        cid = chat.get("id")
        if (
            chat.get("type") == "private"
            and isinstance(cid, int)
            and (tap.get("from") or {}).get("id") == cid
            and isinstance(tap.get("data"), str)
        ):
            answer = decide(conn, cid, tap["data"], now)
            if api:
                api("answerCallbackQuery", {"callback_query_id": tap.get("id"), "text": answer})
                api(
                    "editMessageReplyMarkup",
                    {
                        "chat_id": cid,
                        "message_id": msg.get("message_id"),
                        "reply_markup": {"inline_keyboard": []},
                    },
                )
            send(cid, answer)
        return
    m = update.get("message") or {}
    chat, text = m.get("chat") or {}, m.get("text")
    if chat.get("type") == "private" and isinstance(text, str) and isinstance(chat.get("id"), int):
        who = linked_user(conn, chat["id"])
        if who and text.strip().split(" ")[0] == "/orders":
            send_orders(conn, send, chat["id"], who[0], now)
            return
        reply = handle(conn, chat["id"], text, now)
        if reply:
            for part in message_chunks(
                reply
            ):  # a long answer (many holdings) goes out as several messages
                send(chat["id"], part)


def handle(conn: psycopg.Connection, chat_id: int, text: str, now: datetime) -> str | None:
    """The reply to one message from a chat, or None to stay silent (an unlinked chat gets nothing but the link instructions)."""
    cmd, _, arg = text.strip().partition(" ")
    if cmd == "/start" and arg:
        user = claim(conn, arg.strip(), chat_id, now)
        if user is None:
            return "This link is not valid any more. Open the portal, go to Account, and connect Telegram again."
        who = linked_user(conn, chat_id)
        return f"Connected as {who[1] if who else 'you'}. You will get alerts about your own paper orders here.\n\n{HELP}"
    who = linked_user(conn, chat_id)
    if who is None:
        return "This chat is not connected. Sign in to the portal, open Account, and choose Connect Telegram."
    if cmd in ("/start", "/help"):
        return HELP
    if cmd == "/stop":
        unlink(conn, chat_id=chat_id)
        return "Disconnected. No more alerts."
    if cmd == "/status":
        n = conn.execute(
            "SELECT count(*) FROM paper_order o JOIN paper_account a ON a.user_id=o.user_id WHERE a.owner_user_id=%s AND o.status='PENDING'",
            (who[0],),
        ).fetchone()
        return f"Connected as {who[1]}. Orders waiting for your approval: {n[0] if n else 0}."
    if cmd == "/health":
        if not is_operator(conn, chat_id):
            return "This command is for the operator only."
        return health_text(conn, now)
    if cmd == "/watch":
        return watch_text(conn, who[0], arg.split(), now)
    if cmd == "/unwatch":
        if not arg.strip():
            return "Usage: /unwatch SYMBOL, for example /unwatch RELIANCE."
        return "\n".join(
            f"Removed {s.upper()} from your watchlist."
            if watchlist.remove_symbol(conn, who[0], s)
            else f"{s.upper()} is not on your watchlist."
            for s in arg.split()
        )
    if cmd == "/quote":
        return (
            stock_card.card(conn, arg.strip().split(" ")[0], now)
            if arg.strip()
            else "Usage: /quote SYMBOL, for example /quote RELIANCE."
        )
    if cmd == "/signals":
        return signals_text(conn)
    if cmd in ("/pnl", "/positions"):
        # everything the person has: the paper account (simulated), the live account (the platform's own fills) and the real Zerodha
        # account as it is right now, including shares bought by hand that the platform never touched
        owned = sorted(_owned(conn, who[0]), key=lambda a: a[1] != "PAPER")
        out = []
        for key, mode in owned:
            head, rows = account_text(conn, key, now)
            label = (
                "Paper"
                if mode == "PAPER"
                else "Live (the platform's own fills)"
                if cmd == "/positions"
                else "Live"
            )
            out.append(f"{label}: {head if cmd == '/pnl' else rows}")
        if not owned:
            out.append("You have no paper or live account on the platform yet.")
        acct, why = real_account(conn, who[0], now)
        if acct is None:
            out.append(why)
        elif cmd == "/positions":
            out.append(zerodha_positions_text(acct, platform_live_quantities(conn, who[0])))
        else:
            out.append(zerodha_pnl_text(acct, any(m == "LIVE" for _, m in owned)))
        return "\n\n".join(out)
    return HELP
