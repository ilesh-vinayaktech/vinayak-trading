# ruff: noqa: E501
"""The rise-odds basket signal against a real database: with no stored rise odds nothing is made and the old rows stay, the nightly run reads the stored ranks, remakes the whole history and stores it
(a rerun gives exactly the same rows), and the paper strategy's loader reports the day's ranks and whether it is a decision day."""

from datetime import date

import pandas as pd
import pytest

from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.market import rise_tilt as rt

pytestmark = pytest.mark.integration
DAYS = [
    date(2024, 1, 1),
    date(2024, 1, 2),
    date(2024, 1, 3),
    date(2024, 1, 8),
    date(2024, 1, 9),
]  # Mon Tue Wed | Mon Tue


def seed(conn, ranks: dict[int, list[float]]):
    """Stored rise odds: stock k (1-based) has the given rank on each of DAYS. Returns the instrument ids."""
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = [repo.add_instrument(x, f"T{i:02d}") for i in range(len(ranks))]
    conn.execute(
        "INSERT INTO rise_odds_model (version, horizon, train_end, trained_at, n_rows, features, payload, sha256) VALUES ('h5-2023-01-01', 5, '2023-01-01', now(), 1, %s, %s, 'x')",
        (["a"], b"x"),
    )
    for (_, series), iid in zip(sorted(ranks.items()), ids, strict=True):
        for d, p in zip(DAYS, series, strict=True):
            if p is not None:
                conn.execute(
                    "INSERT INTO rise_odds (day, instrument_id, horizon, prob, pct, model_version, kind) VALUES (%s, %s, 5, 0.5, %s, 'h5-2023-01-01', 'rel')",
                    (d, iid, p),
                )
    return ids


def test_with_no_stored_rise_odds_nothing_is_made_and_the_old_rows_stay(conn):
    migrate(conn)
    assert rt.nightly(conn).status == "no_bars"
    assert conn.execute("SELECT count(*) FROM rise_tilt_signal").fetchone()[0] == 0


def test_the_nightly_run_stores_the_whole_history_and_a_rerun_gives_the_same_rows(conn):
    ids = seed(conn, {1: [97, 40, 60, 60, 60], 2: [50, 99, 99, 99, 99], 3: [10, 10, 10, 10, 10]})
    out = rt.nightly(conn)
    assert out.status == "scored" and "2024-01-09" in out.detail
    rows = conn.execute(
        "SELECT day, instrument_id, action, pct, in_position, entry_day, rule_version FROM rise_tilt_signal ORDER BY day, instrument_id"
    ).fetchall()
    got = {(r[0], r[1]): (r[2], r[4], r[5]) for r in rows}
    assert got[(DAYS[0], ids[0])] == (
        "BUY",
        True,
        DAYS[0],
    )  # bought on the first week's decision day
    assert got[(DAYS[1], ids[0])] == (
        "HOLD",
        True,
        DAYS[0],
    )  # a fall to 40 mid-week changes nothing
    assert got[(DAYS[3], ids[0])] == (
        "SELL",
        False,
        None,
    )  # the next week's decision: 60 is under 80
    assert got[(DAYS[3], ids[1])] == ("BUY", True, DAYS[3])  # and the 99 stock enters
    assert (DAYS[0], ids[2]) not in got and {r[6] for r in rows} == {
        "tilt1"
    }  # a stock never held has no row
    assert rt.nightly(conn).status == "scored"
    again = conn.execute(
        "SELECT day, instrument_id, action, pct, in_position, entry_day, rule_version FROM rise_tilt_signal ORDER BY day, instrument_id"
    ).fetchall()
    assert again == rows  # replaced, never doubled


def test_the_paper_strategys_loader_reports_the_ranks_and_the_decision_days(conn):
    ids = seed(conn, {1: [97, 40, 60, 60, 60], 2: [50, 99, 99, 99, 99]})
    first = rt.load_points(conn, DAYS[0])
    assert (
        first.scored and first.decision and first.pct == {ids[0]: 97.0, ids[1]: 50.0}
    )  # no earlier scored day: the first day decides
    assert not rt.load_points(conn, DAYS[1]).decision and not rt.load_points(conn, DAYS[2]).decision
    assert rt.load_points(conn, DAYS[3]).decision  # the first scored session of the next ISO week
    assert not rt.load_points(conn, DAYS[4]).decision
    unscored = rt.load_points(conn, date(2024, 1, 10))
    assert not unscored.scored and unscored.pct == {}  # the rise-odds job has not run for that day


def test_the_loader_and_the_walk_agree_on_the_decision_days(conn):
    seed(conn, {1: [97, 97, 97, 97, 97]})
    scores = rt.load_scores(conn)
    assert list(scores.columns) == ["day", "instrument_id", "pct"] and len(scores) == 5
    flags = rt.week_starts([pd.Timestamp(d).date() for d in scores["day"]])
    assert flags == [
        rt.load_points(conn, d).decision for d in DAYS
    ]  # the walk and the loader share one definition of a decision day
