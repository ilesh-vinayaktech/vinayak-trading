# ruff: noqa: E501
"""The model provider allows 40 requests a minute. The limiter counts requests in the database (so every process shares one count), keeps a margin under the limit, and never lets any 60 seconds hold more than its cap."""

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from algo.core.clock import SimClock
from algo.data.store.migrate import migrate
from algo.llm import ratelimit

pytestmark = pytest.mark.integration
START = datetime(2026, 11, 24, 10, 0, tzinfo=UTC)


@pytest.fixture
def lim(conn, pg_url):
    migrate(conn)
    clock = SimClock(START)
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        clock.advance(timedelta(seconds=s))

    connect = lambda: psycopg.connect(pg_url, autocommit=True)  # noqa: E731
    return (
        conn,
        clock,
        slept,
        lambda **kw: ratelimit.acquire(
            connect, now=clock.now, sleep=sleep, rpm=kw.pop("rpm", 40), **kw
        ),
    )


def test_the_cap_keeps_a_margin_under_the_providers_limit():
    assert ratelimit.cap_for(40) == 36
    assert ratelimit.cap_for(10) == 9
    assert ratelimit.cap_for(1) == 1  # never zero: a one-a-minute plan still gets its one


def test_requests_inside_the_cap_go_straight_through_and_are_recorded(lim):
    conn, clock, slept, acquire = lim
    for _ in range(36):
        acquire(purpose="review")
    assert slept == []
    assert conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 36


def test_the_next_request_waits_until_the_oldest_leaves_the_minute(lim):
    conn, clock, slept, acquire = lim
    for _ in range(36):
        acquire(purpose="review")
    acquire(purpose="review", max_wait_s=120)
    assert (
        len(slept) == 1 and 59 <= slept[0] <= 62
    )  # the whole batch went in at one instant, so a full minute's wait


def test_in_any_sixty_seconds_never_more_than_the_cap_however_many_are_asked_for(lim):
    conn, clock, slept, acquire = lim
    times = []
    for _ in range(150):
        acquire(purpose="review", max_wait_s=3600)
        times.append(clock.now())
    cap = ratelimit.cap_for(40)
    worst = max(sum(1 for u in times if t <= u < t + timedelta(seconds=60)) for t in times)
    assert worst <= cap and len(times) == 150


def test_a_wait_longer_than_the_caller_will_stand_is_refused_with_the_time_to_try_again(lim):
    conn, clock, slept, acquire = lim
    for _ in range(36):
        acquire(purpose="review")
    with pytest.raises(ratelimit.Busy) as e:
        acquire(purpose="review", max_wait_s=5)
    assert 50 <= e.value.retry_in_s <= 62
    assert (
        slept == [] and conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 36
    )  # a refused request is not counted


def test_requests_older_than_a_minute_do_not_count_and_old_rows_are_swept(lim):
    conn, clock, slept, acquire = lim
    for _ in range(36):
        acquire(purpose="review")
    clock.advance(timedelta(seconds=61))
    acquire(purpose="review")
    assert slept == []
    clock.advance(timedelta(days=2))
    acquire(purpose="review")
    assert (
        conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 1
    )  # the day-old rows are gone
