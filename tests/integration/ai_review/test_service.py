# ruff: noqa: E501
"""The review service: the cache, the rate limit, what is stored, and what happens when the model misbehaves. The model is a fake transport; the database is real."""

import json
from datetime import UTC, date, datetime, timedelta

import numpy as np
import psycopg
import pytest
from psycopg.types.json import Jsonb

from algo.ai_review import service
from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.llm.client import LlmConfig
from algo.llm.ratelimit import Busy

pytestmark = pytest.mark.integration
START = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
LAST = date(2026, 11, 23)
CFG = LlmConfig("nvapi-SECRET", "vendor/small", "https://api.example/v1", 40, 30.0)


def answer(**over):
    d = {
        "up": 61,
        "sideways": 24,
        "down": 15,
        "summary": "Trend up.",
        "reasons": ["a"],
        "risks": ["b"],
        "would_change_mind": ["c"],
        **over,
    }
    return json.dumps(
        {
            "model": "vendor/small",
            "choices": [{"message": {"content": json.dumps(d)}}],
            "usage": {"total_tokens": 321},
        }
    ).encode()


class Fake:
    def __init__(self, status=200, body=None):
        self.status, self.body, self.calls = status, body if body is not None else answer(), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append(json.loads(body))
        return self.status, self.body


@pytest.fixture
def env(conn, pg_url):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    aaa, bare = repo.add_instrument(x, "AAA"), repo.add_instrument(x, "BARE")
    d = LAST
    close = 100 * np.exp(np.cumsum(np.random.default_rng(1).normal(0.001, 0.01, 40)))
    days = []
    while len(days) < 40:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    for c, day in zip(close, days[::-1], strict=True):
        conn.execute(
            "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s,%s::date + time '03:45',%s,%s,%s,%s,1000000,'EQ','nse',1,now())",
            (aaa, day, c, c * 1.01, c * 0.99, c),
        )
    conn.execute(
        "INSERT INTO screener_snapshot (instrument_id, as_of, row, built_at) VALUES (%s,%s,%s,now())",
        (aaa, LAST, Jsonb({"symbol": "AAA", "pe": 18.0})),
    )
    clock = SimClock(START)
    sleeps = []

    def run(instrument=aaa, cfg=CFG, http=None, max_wait_s=20.0, **kw):
        return service.review(
            conn,
            connect=lambda: psycopg.connect(pg_url, autocommit=True),
            cfg=cfg,
            instrument_id=instrument,
            now=clock.now,
            sleep=lambda s: (sleeps.append(s), clock.advance(timedelta(seconds=s))),
            http=http,
            max_wait_s=max_wait_s,
            **kw,
        )

    return conn, aaa, bare, clock, run, sleeps


def test_a_new_review_asks_the_model_once_stores_it_and_counts_one_request_against_the_limit(env):
    conn, aaa, _, _, run, _ = env
    http = Fake()
    r = run(http=http)
    assert (
        r["symbol"],
        r["direction"],
        r["confidence"],
        r["horizon_days"],
        r["as_of"],
        r["cached"],
    ) == ("AAA", "up", 61, 5, "2026-11-23", False)
    assert r["summary"] == "Trend up." and r["reasons"] == ["a"] and r["model"] == "vendor/small"
    assert len(http.calls) == 1 and http.calls[0]["model"] == "vendor/small"
    assert "AAA" in http.calls[0]["messages"][1]["content"] and "SECRET" not in json.dumps(
        http.calls[0]
    )
    row = conn.execute(
        "SELECT direction, confidence, tokens, prompt_version, length(facts_hash), scored_at FROM ai_review"
    ).fetchone()
    assert row == ("up", 61, 321, "v2", 64, None)
    assert conn.execute("SELECT count(*) FROM llm_call WHERE purpose='review'").fetchone()[0] == 1


def test_asking_again_the_same_day_returns_the_stored_review_with_no_new_request(env):
    conn, _, _, _, run, _ = env
    http = Fake()
    first = run(http=http)
    again = run(http=http)
    assert (
        again["cached"] is True
        and again["review_id"] == first["review_id"]
        and len(http.calls) == 1
    )
    assert (
        conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 1
    )  # a repeat click costs nothing against the limit


def test_another_model_is_another_review_so_models_can_be_compared(env):
    conn, _, _, _, run, _ = env
    run(http=Fake())
    other = LlmConfig("k", "vendor/other", CFG.base_url, 40, 30.0)
    run(cfg=other, http=Fake(body=answer(up=10, sideways=20, down=70)))
    assert [
        r[0] for r in conn.execute("SELECT model FROM ai_review ORDER BY model").fetchall()
    ] == ["vendor/other", "vendor/small"]


def test_an_answer_that_does_not_fit_is_not_stored_but_the_request_it_cost_is_counted(env):
    conn, _, _, _, run, _ = env
    with pytest.raises(service.ReviewError, match="could not be used"):
        run(http=Fake(body=answer(up=90)))
    assert conn.execute("SELECT count(*) FROM ai_review").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 1


def test_a_provider_failure_or_a_429_is_a_clear_error_and_stores_nothing(env):
    conn, _, _, _, run, _ = env
    with pytest.raises(service.ReviewError, match="HTTP 500"):
        run(http=Fake(status=500, body=b"nvapi-SECRET leaked"))
    with pytest.raises(service.ReviewError, match="too many requests"):
        run(http=Fake(status=429, body=b"{}"))
    assert conn.execute("SELECT count(*) FROM ai_review").fetchone()[0] == 0


def test_an_overloaded_provider_is_retried_and_each_try_counts_but_three_failures_are_an_error(env):
    conn, _, _, _, run, sleeps = env
    good, calls = Fake(), []

    def flaky(url, headers, body, timeout):  # HTTP 503 twice, then an answer
        calls.append(1)
        return (503, b"overloaded") if len(calls) < 3 else good(url, headers, body, timeout)

    assert run(http=flaky)["direction"] == "up" and len(calls) == 3 and sleeps == [2.0, 4.0]
    assert conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 3
    with pytest.raises(service.ReviewError, match="HTTP 503.*Try again"):
        run(
            cfg=LlmConfig("k", "vendor/other", CFG.base_url, 40, 30.0),
            http=Fake(status=503, body=b"x"),
        )  # another model: not cached


def test_with_the_limit_in_use_the_review_waits_a_little_or_is_refused_with_a_time_to_retry(env):
    conn, _, _, clock, run, sleeps = env
    for _ in range(36):  # the whole minute's allowance is spent
        conn.execute(
            "INSERT INTO llm_call (called_at, purpose) VALUES (%s,'review')", (clock.now(),)
        )
    with pytest.raises(Busy):
        run(http=Fake(), max_wait_s=5)
    assert conn.execute("SELECT count(*) FROM ai_review").fetchone()[0] == 0
    r = run(http=Fake(), max_wait_s=90)  # willing to wait out the minute
    assert r["cached"] is False and len(sleeps) == 1 and 59 <= sleeps[0] <= 62


def test_no_configuration_or_no_bars_is_said_plainly_and_calls_nothing(env):
    conn, _, bare, _, run, _ = env
    http = Fake()
    with pytest.raises(service.NotConfigured):
        run(cfg=None, http=http)
    with pytest.raises(service.ReviewError, match="no daily bars"):
        run(instrument=bare, http=http)
    assert http.calls == [] and conn.execute("SELECT count(*) FROM llm_call").fetchone()[0] == 0


def test_the_stored_review_can_be_looked_up_without_asking_the_model(env):
    conn, aaa, bare, _, run, _ = env
    assert service.latest(conn, aaa, "vendor/small") is None
    run(http=Fake())
    got = service.latest(conn, aaa, "vendor/small")
    assert got is not None and got["cached"] is True and got["direction"] == "up"
    assert (
        service.latest(conn, aaa, "vendor/other") is None
        and service.latest(conn, bare, "vendor/small") is None
    )
