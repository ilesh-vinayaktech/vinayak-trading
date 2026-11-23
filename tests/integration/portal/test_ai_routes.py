# ruff: noqa: E501
"""The AI review endpoints: who may ask, what comes back, and what a person sees when the model, the key or the rate limit is not available."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from algo.core.clock import SimClock
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.llm.client import LlmConfig
from tests.support.portal import add_user, make_app, settings, sign_in

pytestmark = pytest.mark.integration
START = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
LAST = date(2026, 11, 23)
CFG = LlmConfig("nvapi-SECRET", "vendor/small", "https://api.example/v1", 40, 30.0)


def model_answer(direction="up", confidence=64):
    d = {
        "direction": direction,
        "confidence": confidence,
        "summary": "Trend up.",
        "reasons": ["a"],
        "risks": ["b"],
        "would_change_mind": ["c"],
    }
    return json.dumps(
        {
            "model": "vendor/small",
            "choices": [{"message": {"content": json.dumps(d)}}],
            "usage": {"total_tokens": 100},
        }
    ).encode()


@pytest.fixture
def env(conn, pg_url, tmp_path):
    migrate(conn)
    clock = SimClock(START)
    app = make_app(pg_url, tmp_path, portal=settings(clock))
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    iid = repo.add_instrument(x, "AAA")
    d, n = LAST, 0
    while n < 30:
        if d.weekday() < 5:
            conn.execute(
                "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s,%s::date + time '03:45',100,101,99,100,1000,'EQ','nse',1,now())",
                (iid, d),
            )
            n += 1
        d -= timedelta(days=1)
    calls = []
    app.state.llm_config = CFG
    app.state.llm_http = lambda url, headers, body, timeout: (
        calls.append(1),
        (200, model_answer()),
    )[1]
    app.state.llm_sleep = lambda s: clock.advance(timedelta(seconds=s))
    add_user(conn, clock, "TRADER", "jane@example.com")
    add_user(conn, clock, "VIEWER", "view@example.com")
    return conn, app, clock, calls, sign_in(app, "jane@example.com")


def test_nobody_signed_out_and_no_viewer_may_spend_the_models_quota(env):
    conn, app, clock, calls, c = env
    assert TestClient(app).get("/api/ai/review", params={"symbol": "AAA"}).status_code in (401, 403)
    viewer = sign_in(app, "view@example.com")
    assert (
        viewer.get("/api/ai/review", params={"symbol": "AAA"}).status_code == 200
    )  # reading a stored review is research
    assert (
        viewer.post("/api/ai/review", json={"symbol": "AAA"}).status_code == 403
    )  # asking the model costs quota
    assert calls == []


def test_before_any_review_the_page_gets_the_record_and_whether_the_feature_is_on(env):
    conn, app, clock, calls, c = env
    got = c.get("/api/ai/review", params={"symbol": "AAA"}).json()
    assert got["enabled"] is True and got["model"] == "vendor/small" and got["review"] is None
    assert got["record"]["scored"] == 0 and got["record"]["unproven"] is True
    app.state.llm_config = None
    assert c.get("/api/ai/review", params={"symbol": "AAA"}).json() == {
        "enabled": False,
        "model": None,
        "review": None,
        "record": None,
    }


def test_asking_returns_the_review_and_asking_again_returns_the_same_one_without_the_model(env):
    conn, app, clock, calls, c = env
    first = c.post("/api/ai/review", json={"symbol": "aaa"}).json()  # a lower-case symbol is fine
    assert (first["symbol"], first["direction"], first["confidence"], first["cached"]) == (
        "AAA",
        "up",
        64,
        False,
    )
    again = c.post("/api/ai/review", json={"symbol": "AAA"}).json()
    assert again["cached"] is True and again["review_id"] == first["review_id"] and len(calls) == 1
    got = c.get("/api/ai/review", params={"symbol": "AAA"}).json()
    assert got["review"]["review_id"] == first["review_id"] and got["record"]["reviews"] == 1
    assert "SECRET" not in json.dumps(got)


def test_an_unknown_stock_a_missing_key_a_bad_answer_and_a_busy_limit_each_say_so(env):
    conn, app, clock, calls, c = env
    assert c.post("/api/ai/review", json={"symbol": "NOPE"}).status_code == 404
    assert c.post("/api/ai/review", json={}).status_code == 422
    app.state.llm_http = lambda *a: (200, model_answer(direction="moon"))
    r = c.post("/api/ai/review", json={"symbol": "AAA"})
    assert r.status_code == 502 and "could not be used" in r.json()["detail"]
    for _ in range(36):
        conn.execute(
            "INSERT INTO llm_call (called_at, purpose) VALUES (%s,'review')", (clock.now(),)
        )
    app.state.llm_http = lambda *a: (200, model_answer())
    busy = c.post("/api/ai/review", json={"symbol": "AAA"})
    assert (
        busy.status_code == 429
        and int(busy.headers["retry-after"]) >= 1
        and "try again in" in busy.json()["detail"]
    )
    app.state.llm_config = None
    assert c.post("/api/ai/review", json={"symbol": "AAA"}).status_code == 503
