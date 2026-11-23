# ruff: noqa: E501
"""The signed-in user's own Telegram link: ask for a connect link, see whether connected, disconnect."""

from __future__ import annotations

import hmac
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from algo.api.security import CurrentUser, PortalSettings, WConn
from algo.portal import audit, telegram

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.get("")
def status(who: CurrentUser, conn: WConn) -> dict[str, Any]:
    return {
        "enabled": bool(os.environ.get("ALGO_TELEGRAM_BOT")),
        "linked": telegram.is_linked(conn, who.session.user_id),
    }


@router.post("/link")
def link(request: Request, who: CurrentUser, conn: WConn) -> dict[str, str]:
    bot = os.environ.get("ALGO_TELEGRAM_BOT", "").lstrip("@")
    if not bot:
        raise HTTPException(503, "Telegram is not set up on this server")
    st: PortalSettings = request.app.state.portal
    raw = telegram.start_link(conn, who.session.user_id, st.clock.now())
    return {"url": f"https://t.me/{bot}?start={raw}"}


@router.delete("")
def unlink(request: Request, who: CurrentUser, conn: WConn) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    gone = telegram.unlink(conn, user_id=who.session.user_id)
    if gone:
        audit.record(
            conn,
            now=st.clock.now(),
            action="telegram.unlink",
            actor_user_id=who.session.user_id,
            actor_label=who.session.email,
        )
    return {"linked": False}


@router.post("/webhook")
async def webhook(request: Request, conn: WConn) -> dict[str, bool]:
    """Telegram's push of one update. Public (Telegram has no session), so it is accepted only with the secret we gave setWebhook."""
    secret = os.environ.get("ALGO_TELEGRAM_WEBHOOK_SECRET", "")
    got = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not secret or not hmac.compare_digest(got.encode(), secret.encode()):
        raise HTTPException(403, "bad secret")
    send = getattr(request.app.state, "telegram_send", None)
    if send is None:
        send = telegram.sender(os.environ.get("ALGO_TELEGRAM_TOKEN", ""))
    api = getattr(request.app.state, "telegram_api", None) or telegram.make_api(
        os.environ.get("ALGO_TELEGRAM_TOKEN", "")
    )
    st: PortalSettings = request.app.state.portal
    update = await request.json()
    if isinstance(update, dict):
        # off the event loop: a reply may read the broker account over the network
        await run_in_threadpool(telegram.process_update, conn, update, send, st.clock.now(), api)
    return {"ok": True}
