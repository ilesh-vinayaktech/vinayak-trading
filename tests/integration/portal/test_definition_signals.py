# ruff: noqa: E501, F811
"""A generated definition's buy/sell decisions for one stock on the chart: stored values inside the stored window, the days after it computed in memory, nothing written."""

from datetime import date

import pytest

from algo.core.clock import SimClock
from algo.data.readiness import Readiness
from algo.factory import generate
from algo.factory import registry as freg
from algo.features import job, store
from tests.integration.alpha.test_run import world  # noqa: F401 - 8 stocks, stored ret_5d/ret_20d to the development end (2026-02-28), bars to early March
from tests.integration.features.test_store import NOW
from tests.support.portal import add_user, make_app, settings, sign_in

pytestmark = pytest.mark.integration
DEFN = generate.definition_for(
    generate.Hypothesis(1, 1, "ret_20d", "1", 1, "POSITIVE", 0.05, 0.001)
)  # daily
URL = f"/api/strategies/definitions/{DEFN.strategy_id}/1/signals"


@pytest.fixture
def chart(world, pg_url, tmp_path):
    conn, ids, fid = world
    store.set_status(conn, "traded_value_20d", "1", "USABLE", by="owner", reason="test", now=NOW)
    from tests.integration.alpha.test_run import JAN

    job.run(conn, fid, JAN, NOW, "abc", ready=lambda c, n: Readiness())
    freg.register(conn, DEFN, by="agent", reason="generated", now=NOW)
    clock = SimClock(NOW)
    add_user(conn, clock, "TRADER", "jane@example.com")
    add_user(conn, clock, "VIEWER", "viewer@example.com")
    conn.commit()
    return conn, ids, make_app(pg_url, tmp_path, portal=settings(clock))


def test_only_people_who_may_use_strategies_read_a_definitions_decisions(chart):
    conn, ids, app = chart
    q = {"instrument_id": ids[0], "start": "2026-01-02", "end": "2026-02-27"}
    assert sign_in(app, "viewer@example.com").get(URL, params=q).status_code == 403


def test_decisions_stop_at_the_research_end_and_nothing_after_it_is_computed_or_stored(chart):
    conn, ids, app = chart
    c = sign_in(app, "jane@example.com")
    r = c.get(URL, params={"instrument_id": ids[0], "start": "2026-01-02", "end": "2026-03-06"})
    assert r.status_code == 200, r.text
    body = r.json()
    days = [d["day"] for d in body["days"]]
    assert (
        days[0] >= "2026-01-02" and days[-1] <= "2026-02-28"
    )  # policy v3 section 6: nothing after the research window, whatever was asked
    assert body["strategy"].endswith("v1")
    assert conn.execute(
        "SELECT count(*) FROM definition_signal_day WHERE day > '2026-02-28'"
    ).fetchone() == (0,)
    assert conn.execute(
        "SELECT count(*) FROM feature_run WHERE month >= '2026-03-01'"
    ).fetchone() == (0,)


def test_a_range_wholly_after_the_research_end_is_empty_and_a_bad_request_is_refused(chart):
    conn, ids, app = chart
    c = sign_in(app, "jane@example.com")
    r = c.get(URL, params={"instrument_id": ids[0], "start": "2026-03-02", "end": "2026-03-06"})
    assert r.status_code == 200 and r.json()["days"] == []
    assert (
        c.get(
            URL, params={"instrument_id": ids[0], "start": "2026-03-06", "end": "2026-03-02"}
        ).status_code
        == 422
    )
    assert (
        c.get(
            URL, params={"instrument_id": ids[0], "start": "2010-01-01", "end": "2026-03-02"}
        ).status_code
        == 422
    )  # over 11 years
    assert (
        c.get(
            URL, params={"instrument_id": 999999, "start": "2026-01-02", "end": "2026-02-01"}
        ).status_code
        == 404
    )
    assert (
        c.get(
            "/api/strategies/definitions/ALPHA_NOPE_H1/1/signals",
            params={"instrument_id": ids[0], "start": "2026-01-02", "end": "2026-02-01"},
        ).status_code
        == 404
    )


def test_the_decisions_are_kept_and_a_later_request_computes_only_the_new_days(chart, monkeypatch):
    from algo.factory import signals as sig

    conn, ids, app = chart
    c = sign_in(app, "jane@example.com")
    asked: list[list] = []
    real = sig.compute
    monkeypatch.setattr(
        sig,
        "compute",
        lambda conn_, defn, iid, days, *a, **kw: (
            asked.append(list(days)),
            real(conn_, defn, iid, days, *a, **kw),
        )[1],
    )
    q = {"instrument_id": ids[0], "start": "2026-01-02"}
    first = c.get(URL, params={**q, "end": "2026-02-20"}).json()
    assert len(asked) == 1 and len(asked[0]) == len(first["days"])
    series = conn.execute("SELECT first_day, last_day FROM definition_signal_series").fetchall()
    assert len(series) == 1 and str(series[0][1]) == first["days"][-1]["day"]
    again = c.get(URL, params={**q, "end": "2026-02-20"}).json()
    assert len(asked) == 2 and asked[1] == []  # nothing new: served from the stored decisions
    assert again == first
    longer = c.get(URL, params={**q, "end": "2026-02-27"}).json()
    assert [d.isoformat() for d in asked[2]] == [
        d["day"] for d in longer["days"][len(first["days"]) :]
    ]  # only the new sessions were computed
    assert asked[2] and all(d.isoformat() <= "2026-02-27" for d in asked[2])
    assert [d["day"] for d in longer["days"]][: len(first["days"])] == [
        d["day"] for d in first["days"]
    ]
    assert [(d["action"], d["holding_after"]) for d in longer["days"][: len(first["days"])]] == [
        (d["action"], d["holding_after"]) for d in first["days"]
    ]
    assert conn.execute("SELECT count(*) FROM definition_signal_day").fetchone() == (
        len(longer["days"]),
    )


def test_a_request_that_starts_before_the_kept_range_recomputes_and_replaces_it(chart, monkeypatch):
    from algo.factory import signals as sig

    conn, ids, app = chart
    c = sign_in(app, "jane@example.com")
    asked: list[list] = []
    real = sig.compute
    monkeypatch.setattr(
        sig,
        "compute",
        lambda conn_, defn, iid, days, *a, **kw: (
            asked.append(list(days)),
            real(conn_, defn, iid, days, *a, **kw),
        )[1],
    )
    c.get(URL, params={"instrument_id": ids[0], "start": "2026-02-02", "end": "2026-02-27"})
    wider = c.get(
        URL, params={"instrument_id": ids[0], "start": "2026-01-12", "end": "2026-02-27"}
    ).json()
    assert len(asked) == 2 and len(asked[1]) == len(wider["days"])  # the whole wider range
    assert (
        conn.execute("SELECT first_day FROM definition_signal_series").fetchone()[0].isoformat()
        == wider["days"][0]["day"]
    )
    assert conn.execute("SELECT count(*) FROM definition_signal_series").fetchone() == (1,)


def test_a_scratch_definition_runs_on_the_chart_and_nothing_is_stored(chart):
    conn, ids, app = chart
    c = sign_in(app, "jane@example.com")
    body = {
        "definition": DEFN.model_dump(mode="json"),
        "instrument_id": ids[0],
        "start": "2026-01-02",
        "end": "2026-03-06",
    }
    r = c.post("/api/strategies/definitions/try", json=body)
    assert r.status_code == 200, r.text
    days = r.json()["days"]
    assert (
        days and days[-1]["day"] > "2026-02-28"
    )  # a definition the owner typed is shown to the latest bar, past the research end (owner decision 2026-11-21)
    assert any(
        "NOT untouched" in n for n in r.json()["notes"]
    )  # and says the holdout dates are not clean for it
    assert r.json()["strategy"].endswith("(scratch)")
    for t in ("definition_signal_series", "definition_signal_day"):
        assert conn.execute(f"SELECT count(*) FROM {t}").fetchone() == (0,)
    live = c.get(
        URL, params={"instrument_id": ids[0], "start": "2026-01-02", "end": "2026-02-27"}
    ).json()
    assert [(d["day"], d["action"]) for d in live["days"]] == [
        (d["day"], d["action"]) for d in days if d["day"] <= "2026-02-27"
    ]  # same answer as the registered run


def test_a_scratch_definition_that_is_invalid_or_not_allowed_is_refused(chart):
    conn, ids, app = chart
    ok = {
        "definition": DEFN.model_dump(mode="json"),
        "instrument_id": ids[0],
        "start": "2026-01-02",
        "end": "2026-02-01",
    }
    url = "/api/strategies/definitions/try"
    assert sign_in(app, "viewer@example.com").post(url, json=ok).status_code == 403
    c = sign_in(app, "jane@example.com")
    assert c.post(url, json={**ok, "definition": {"strategy_id": "X"}}).status_code == 422
    assert c.post(url, json={**ok, "start": "2026-03-01", "end": "2026-01-01"}).status_code == 422
    assert c.post(url, json={**ok, "instrument_id": 999999}).status_code == 404


def test_the_trade_summary_prices_the_marks_of_a_scratch_run(chart):
    conn, ids, app = chart
    c = sign_in(app, "jane@example.com")
    q = {"instrument_id": ids[0], "start": "2026-01-02", "end": "2026-02-27"}
    run = c.post(
        "/api/strategies/definitions/try", json={"definition": DEFN.model_dump(mode="json"), **q}
    ).json()
    marks = [{"day": d["day"], "action": d["action"]} for d in run["days"] if d["action"]]
    url = "/api/strategies/summary/trades"
    r = c.post(url, json={**q, "marks": marks})
    assert r.status_code == 200, r.text
    t = r.json()
    assert (t["buys"], t["sells"]) == (run["summary"]["buys"], run["summary"]["sells"]) and t[
        "qty"
    ] == 100
    perf = t["performance"]
    assert perf["sessions"] == len(run["days"]) and perf["buy_hold"]["exposure_pct"] == "100.00"
    assert perf["by_year"][0]["year"] == 2026
    assert (
        sign_in(app, "viewer@example.com").post(url, json={**q, "marks": marks}).status_code == 403
    )
    assert c.post(url, json={**q, "end": "2025-01-01", "marks": []}).status_code == 422
    assert c.post(url, json={**q, "instrument_id": 999999, "marks": []}).status_code == 404
    assert (
        c.post(url, json={**q, "marks": [{"day": "2026-01-05", "action": "HOLD"}]}).status_code
        == 422
    )


def test_a_stored_window_that_starts_in_a_warm_up_month_with_no_values_still_runs(chart):
    """The stored window can start in a month a feature stored as complete with no values (its warm-up): it used to end in a server error (min() of an empty set)."""
    conn, ids, app = chart
    fid = conn.execute(
        "SELECT freeze_id FROM data_freeze ORDER BY taken_at DESC LIMIT 1"
    ).fetchone()[0]
    job.run(
        conn, fid, date(2025, 6, 1), NOW, "abc", ready=lambda c, n: Readiness()
    )  # months before the first bar: complete runs with no values
    conn.commit()
    assert conn.execute(
        "SELECT count(*) FROM feature_run r JOIN feature_definition d USING (feature_id) WHERE d.name='traded_value_20d' AND r.month='2025-06-01' AND r.rows=0 AND r.status='complete'"
    ).fetchone() == (1,)
    c = sign_in(app, "jane@example.com")
    q = {"instrument_id": ids[0], "start": "2026-01-02", "end": "2026-02-27"}
    r = c.post(
        "/api/strategies/definitions/try", json={"definition": DEFN.model_dump(mode="json"), **q}
    )
    assert r.status_code == 200, r.text
    assert r.json()["days"]


def test_a_json_strategy_the_owner_registered_is_shown_to_the_latest_bar_but_a_generated_definition_is_not(
    chart,
):
    conn, ids, app = chart
    c = sign_in(app, "jane@example.com")
    mine = {**DEFN.model_dump(mode="json"), "strategy_id": "TRY_OWNER_JSON", "version": 1}
    made = c.post(
        "/api/strategies/definitions/register",
        json={"definition": mine, "name": "Owner JSON", "reason": "owner wants it shown to today"},
    )
    assert made.status_code == 200, made.text
    q = {"instrument_id": ids[0], "start": "2026-01-02", "end": "2026-03-06"}
    own = c.get(f"/api/strategies/{made.json()['config_id']}/signals", params=q).json()
    assert (
        own["days"][-1]["day"] > "2026-02-28"
        and own["strategy"] == "Owner JSON"
        and any("NOT untouched" in n for n in own["notes"])
    )
    gen = c.get(URL, params=q).json()  # the generated definition registered by the fixture
    assert gen["days"][-1]["day"] <= "2026-02-28" and not any(
        "NOT untouched" in n for n in gen["notes"]
    )
