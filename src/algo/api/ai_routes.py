# ruff: noqa: E501
"""AI review of a stock: ask the model (once per stock, day and model; the answer is kept), read the stored one, and see how the model's earlier calls turned out. The model, its key and the provider's rate limit
come from the environment (algo.llm.client.from_env); tests replace them on `app.state`. Asking costs the provider's quota, so it needs a trader's permission; reading is research."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from algo.ai_review import scoring, service
from algo.api.security import CurrentUser, PortalSettings, WConn
from algo.llm import ratelimit
from algo.llm.client import Http, LlmConfig, from_env

router = APIRouter(prefix="/api/ai", tags=["ai"])


class AskBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)


def _cfg(request: Request) -> LlmConfig | None:
    state = request.app.state
    return state.llm_config if hasattr(state, "llm_config") else from_env(os.environ)


def _instrument(conn: Any, symbol: str) -> int:
    row = conn.execute(
        "SELECT instrument_id FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (symbol.strip().upper(),),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {symbol.strip().upper()}")
    return int(row[0])


@router.get("/review")
def read(symbol: str, request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    cfg = _cfg(request)
    if cfg is None:
        return {"enabled": False, "model": None, "review": None, "record": None}
    iid = _instrument(conn, symbol)
    return {
        "enabled": True,
        "model": cfg.model,
        "review": service.latest(conn, iid, cfg.model),
        "record": scoring.record(conn, cfg.model),
    }


@router.post("/review", response_model=None)
def ask(
    body: AskBody, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, Any] | JSONResponse:
    st: PortalSettings = request.app.state.portal
    iid = _instrument(conn, body.symbol)
    http: Http | None = getattr(request.app.state, "llm_http", None)
    sleep: Callable[[float], None] = getattr(request.app.state, "llm_sleep", time.sleep)
    dsn = request.app.state.dsn
    try:
        return service.review(
            conn,
            connect=lambda: psycopg.connect(dsn, autocommit=True),
            cfg=_cfg(request),
            instrument_id=iid,
            now=st.clock.now,
            sleep=sleep,
            http=http,
            max_wait_s=15.0,
        )
    except service.NotConfigured as e:
        raise HTTPException(503, str(e)) from e
    except ratelimit.Busy as e:
        wait = max(1, int(e.retry_in_s) + 1)
        return JSONResponse(
            {
                "detail": f"The AI review is busy (the model allows only so many requests a minute): try again in {wait} s."
            },
            status_code=429,
            headers={"Retry-After": str(wait)},
        )
    except service.ReviewError as e:
        raise HTTPException(
            424, str(e)
        ) from e  # not 502: Cloudflare replaces an origin 502 with its own "Bad gateway" page and the reason is lost
