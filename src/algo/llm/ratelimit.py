# ruff: noqa: E501
"""Keeps requests to the model provider under its rate limit (40 a minute on the free tier; the owner asked for it to be followed). Every request is recorded in `llm_call` and the count of the last 60 seconds is taken
under a Postgres advisory lock, so the API, the scoring job and any second worker share one count. The cap keeps a 10% margin under the provider's number (clocks differ by a little and the provider counts on its own
side). A request that would have to wait longer than the caller will stand is refused with the time to try again, so a web request never hangs. Time and sleeping are injected."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime, timedelta

import psycopg

WINDOW = timedelta(seconds=60)
LOCK_KEY = 87_340_001  # advisory lock id: any fixed number nothing else uses
KEEP = timedelta(days=1)


class Busy(RuntimeError):
    def __init__(self, retry_in_s: float) -> None:
        super().__init__(
            f"the model provider's rate limit is in use: try again in {math.ceil(retry_in_s)} s"
        )
        self.retry_in_s = retry_in_s


def cap_for(rpm: int) -> int:
    """Requests allowed in any 60 seconds: 90% of the provider's limit, never less than one."""
    return max(1, math.floor(rpm * 0.9))


def acquire(
    connect: Callable[[], psycopg.Connection],
    *,
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
    rpm: int,
    purpose: str,
    max_wait_s: float = 20.0,
) -> None:
    """Return once a request may be sent (and it has been counted). Raises Busy when that would take longer than `max_wait_s`."""
    cap, waited = cap_for(rpm), 0.0
    while True:
        wait = 0.0
        with connect() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            t = now()
            conn.execute("DELETE FROM llm_call WHERE called_at < %s", (t - KEEP,))
            times = [
                r[0]
                for r in conn.execute(
                    "SELECT called_at FROM llm_call WHERE called_at > %s ORDER BY called_at",
                    (t - WINDOW,),
                ).fetchall()
            ]
            if len(times) < cap:
                conn.execute(
                    "INSERT INTO llm_call (called_at, purpose) VALUES (%s, %s)", (t, purpose)
                )
                return
            wait = (
                times[len(times) - cap] + WINDOW - t
            ).total_seconds() + 0.05  # when the request that fills the cap leaves the minute
        if waited + wait > max_wait_s:
            raise Busy(wait)
        sleep(wait)
        waited += wait
