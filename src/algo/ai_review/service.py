# ruff: noqa: E501
"""One AI review of one stock: the cache, the rate limit, the model call and the storage. A review is kept per stock, day (the last bar it saw), model and prompt version, so asking again the same day returns
it and costs nothing against the provider's rate limit. Every request to the model is counted by `ratelimit.acquire` first. A failure is a `ReviewError` with a message that is safe to show; nothing is stored then."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from algo.ai_review import facts as facts_mod
from algo.ai_review import prompt
from algo.llm import ratelimit
from algo.llm.client import Http, LlmConfig, LlmError, LlmUnavailable, chat, urllib_post


class ReviewError(RuntimeError):
    """A review could not be made; the message is for the person."""


class NotConfigured(ReviewError):
    def __init__(self) -> None:
        super().__init__("The AI review is not set up on this server (no model key).")


ATTEMPTS = 3  # tries when the provider answers 5xx
COLUMNS = "review_id, instrument_id, as_of, model, prompt_version, direction, confidence, horizon_days, summary, detail, created_at"


def _as_of(conn: psycopg.Connection, instrument_id: int) -> Any:
    row = conn.execute(
        "SELECT max((ts AT TIME ZONE 'Asia/Kolkata')::date) FROM bar_1d WHERE instrument_id=%s AND source='nse'",
        (instrument_id,),
    ).fetchone()
    return None if row is None else row[0]


def _out(conn: psycopg.Connection, row: tuple[Any, ...], *, cached: bool) -> dict[str, Any]:
    symbol = conn.execute(
        "SELECT symbol FROM instrument WHERE instrument_id=%s", (row[1],)
    ).fetchone()
    d = row[9] or {}
    return {
        "review_id": str(row[0]), "symbol": symbol[0] if symbol else "", "as_of": row[2].isoformat(), "model": row[3], "prompt_version": row[4],
        "direction": row[5], "confidence": row[6], "horizon_days": row[7], "summary": row[8],
        "reasons": d.get("reasons", []), "risks": d.get("risks", []), "would_change_mind": d.get("would_change_mind", []),
        "probs": d.get("probs"),  # None on a v1 review (one self-rated confidence only)
        "created_at": row[10].isoformat(), "cached": cached,
    }  # fmt: skip


def latest(conn: psycopg.Connection, instrument_id: int, model: str) -> dict[str, Any] | None:
    """The stored review of this stock for its newest bar day by this model, or None. Asks nobody."""
    as_of = _as_of(conn, instrument_id)
    if as_of is None:
        return None
    row = conn.execute(
        f"SELECT {COLUMNS} FROM ai_review WHERE instrument_id=%s AND as_of=%s AND model=%s AND prompt_version=%s",
        (instrument_id, as_of, model, prompt.PROMPT_VERSION),
    ).fetchone()
    return None if row is None else _out(conn, row, cached=True)


def review(
    conn: psycopg.Connection,
    *,
    connect: Callable[[], psycopg.Connection],
    cfg: LlmConfig | None,
    instrument_id: int,
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
    http: Http | None = None,
    max_wait_s: float = 20.0,
) -> dict[str, Any]:
    if cfg is None:
        raise NotConfigured
    stored = latest(conn, instrument_id, cfg.model)
    if stored is not None:
        return stored
    try:
        f = facts_mod.gather(conn, instrument_id, now())
    except facts_mod.NoData as e:
        raise ReviewError(str(e)) from e
    messages = prompt.build(f)
    for attempt in range(ATTEMPTS):
        ratelimit.acquire(
            connect, now=now, sleep=sleep, rpm=cfg.rpm, purpose="review", max_wait_s=max_wait_s
        )  # may raise Busy: the caller says "try again in N s"; every attempt is counted
        try:
            reply = chat(cfg, messages, http=http or urllib_post)
            break
        except (
            LlmUnavailable
        ) as e:  # an overloaded provider (HTTP 503) is usually fine a moment later
            if attempt == ATTEMPTS - 1:
                raise ReviewError(f"{e}. Try again in a moment.") from e
            sleep(2.0 * (attempt + 1))
        except LlmError as e:
            raise ReviewError(str(e)) from e
    try:
        parsed = prompt.parse(reply.text)
    except prompt.ParseError as e:
        raise ReviewError("The model's answer could not be used. Try again in a moment.") from e
    detail = {
        "reasons": parsed.reasons,
        "risks": parsed.risks,
        "would_change_mind": parsed.would_change_mind,
        "probs": parsed.probs,
    }
    row = conn.execute(
        "INSERT INTO ai_review (instrument_id, as_of, model, prompt_version, direction, confidence, horizon_days, summary, detail, facts_hash, tokens, seconds, created_at)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (instrument_id, as_of, model, prompt_version) DO NOTHING"
        f" RETURNING {COLUMNS}",
        (
            instrument_id,
            f["as_of"],
            cfg.model,
            prompt.PROMPT_VERSION,
            parsed.direction,
            parsed.confidence,
            f["horizon_days"],
            parsed.summary,
            Jsonb(detail),
            facts_mod.fingerprint(f),
            reply.tokens,
            round(reply.seconds, 2),
            now(),
        ),
    ).fetchone()
    if row is None:  # another request stored it first
        stored = latest(conn, instrument_id, cfg.model)
        assert stored is not None
        return stored
    return _out(conn, row, cached=False)


__all__ = ["NotConfigured", "ReviewError", "latest", "review"]
