# ruff: noqa: E501
"""The Telegram side process: pushes each user's own alerts and the daily summary, and registers how messages reach us.
With ALGO_TELEGRAM_WEBHOOK_URL (the public https base, e.g. https://trading.vinayaktechnocrats.com) and ALGO_TELEGRAM_WEBHOOK_SECRET it
registers the webhook (the API answers messages at /api/telegram/webhook). Without them (development) it long-polls instead.
Needs ALGO_DB_URL and ALGO_TELEGRAM_TOKEN; without the token it exits."""

import os
import socket
import sys
import time
from datetime import UTC, datetime

import psycopg

from algo.live import heartbeat
from algo.portal import telegram

SWEEP_EVERY = 30.0
NOTES_EVERY = 300.0  # a watched stock's notes are worked out from the bars and tables: every 5 minutes is plenty


def main() -> int:
    token, db = os.environ.get("ALGO_TELEGRAM_TOKEN"), os.environ.get("ALGO_DB_URL")
    if not (token and db):
        print("telegram bot: set ALGO_TELEGRAM_TOKEN and ALGO_DB_URL")
        return 1
    api = telegram.make_api(token)

    send = telegram.sender(token)

    base = os.environ.get("ALGO_TELEGRAM_WEBHOOK_URL", "").rstrip("/")
    secret = os.environ.get("ALGO_TELEGRAM_WEBHOOK_SECRET", "")
    if base and not secret:
        print("telegram bot: ALGO_TELEGRAM_WEBHOOK_URL needs ALGO_TELEGRAM_WEBHOOK_SECRET")
        return 1
    api(
        "setMyCommands", {"commands": list(telegram.COMMANDS_MENU)}, 20
    )  # the "Menu" button next to the message box
    hooked = False
    offset, last_sweep, last_notes = 0, 0.0, 0.0
    with psycopg.connect(db, autocommit=True) as conn:
        while True:
            if (
                base and not hooked
            ):  # webhook mode: Telegram pushes messages to the API; retried until Telegram accepts it
                hooked = bool(
                    api(
                        "setWebhook",
                        {
                            "url": f"{base}/api/telegram/webhook",
                            "secret_token": secret,
                            "allowed_updates": ["message", "callback_query"],
                        },
                        20,
                    ).get("ok")
                )
                print(
                    f"telegram bot: webhook {'set' if hooked else 'NOT set, will retry'}",
                    flush=True,
                )
            elif (
                not base and not hooked
            ):  # polling mode (development): a leftover webhook would block getUpdates
                hooked = bool(api("deleteWebhook", {}, 20).get("ok"))
            if base:
                time.sleep(SWEEP_EVERY if hooked else 5)
            else:
                got = api(
                    "getUpdates",
                    {
                        "offset": offset,
                        "timeout": 20,
                        "allowed_updates": ["message", "callback_query"],
                    },
                    30,
                )
                if not got.get("ok"):
                    time.sleep(5)  # Telegram or the network is down: wait, do not spin
                for u in got.get("result", []):
                    offset = u["update_id"] + 1
                    telegram.process_update(conn, u, send, datetime.now(UTC), api)
            if time.monotonic() - last_sweep >= SWEEP_EVERY:
                last_sweep = time.monotonic()
                now = datetime.now(UTC)
                telegram.sweep(conn, send, now)
                telegram.sweep_alerts(conn, send, now)
                telegram.daily_summary(conn, send, now)
                telegram.morning_brief(conn, send, now)
                if time.monotonic() - last_notes >= NOTES_EVERY:
                    last_notes = time.monotonic()
                    telegram.sweep_notes(conn, send, now)
                heartbeat.beat(
                    conn,
                    "telegram_bot",
                    "RUNNING",
                    "",
                    now,
                    pid=os.getpid(),
                    host=socket.gethostname(),
                )


if __name__ == "__main__":
    sys.exit(main())
