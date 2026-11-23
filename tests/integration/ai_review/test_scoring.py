# ruff: noqa: E501
"""Scoring: five sessions after a review, it is judged against what the stock did. Reviews not yet due stay unscored; a split in the window makes the return meaningless, so that review is closed without a verdict."""

from datetime import UTC, date, datetime, timedelta

import pytest

from algo.ai_review import scoring
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)
AS_OF = date(2026, 11, 16)  # a Monday


def sessions(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    return conn, repo, x


def stock(conn, repo, x, sym, closes):
    iid = repo.add_instrument(x, sym)
    for d, c in zip(sessions(AS_OF, len(closes)), closes, strict=True):
        conn.execute(
            "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s,%s::date + time '03:45',%s,%s,%s,%s,1000,'EQ','nse',1,now())",
            (iid, d, c, c, c, c),
        )
    return iid


def review(conn, iid, direction, confidence, as_of=AS_OF, model="m"):
    conn.execute(
        "INSERT INTO ai_review (instrument_id, as_of, model, prompt_version, direction, confidence, horizon_days, summary, detail, facts_hash, created_at) VALUES (%s,%s,%s,'v1',%s,%s,5,'s','{}','h',%s)",
        (iid, as_of, model, direction, confidence, NOW),
    )


def market(conn, closes):
    for d, c in zip(sessions(AS_OF, len(closes)), closes, strict=True):
        conn.execute(
            "INSERT INTO index_bar_1d (exchange, symbol, trade_date, open, high, low, close, token, ingested_at) VALUES ('NSE','NIFTY 500',%s,1,1,1,%s,1,%s)",
            (d, c, NOW),
        )


def row(conn, iid):
    return conn.execute(
        "SELECT hit, stock_return::float8, market_return::float8, scored_at IS NOT NULL FROM ai_review WHERE instrument_id=%s",
        (iid,),
    ).fetchone()


def test_a_review_five_sessions_old_is_judged_on_the_stocks_return_and_the_market_is_kept_beside_it(
    env,
):
    conn, repo, x = env
    iid = stock(conn, repo, x, "AAA", [100, 101, 102, 103, 104, 103])  # +3% five sessions on
    market(conn, [1000, 1000, 1000, 1000, 1000, 1010])  # +1%
    review(conn, iid, "up", 70)
    assert scoring.score_due(conn, NOW) == 1
    hit, ret, mret, done = row(conn, iid)
    assert hit is True and ret == pytest.approx(0.03) and mret == pytest.approx(0.01) and done


def test_a_wrong_call_is_scored_wrong_and_sideways_is_judged_against_the_threshold(env):
    conn, repo, x = env
    a = stock(conn, repo, x, "AAA", [100, 100, 100, 100, 100, 95])
    b = stock(conn, repo, x, "BBB", [100, 100, 100, 100, 100, 100.5])
    review(conn, a, "up", 80)
    review(conn, b, "sideways", 55)
    scoring.score_due(conn, NOW)
    assert row(conn, a)[0] is False and row(conn, b)[0] is True


def test_a_review_that_is_not_five_sessions_old_yet_stays_unscored(env):
    conn, repo, x = env
    iid = stock(
        conn, repo, x, "AAA", [100, 101, 102, 103]
    )  # only three sessions after the review day
    review(conn, iid, "up", 60)
    assert scoring.score_due(conn, NOW) == 0
    assert row(conn, iid) == (None, None, None, False)


def test_a_split_in_the_window_closes_the_review_without_a_verdict(env):
    conn, repo, x = env
    iid = stock(
        conn, repo, x, "AAA", [100, 100, 50, 50, 50, 50]
    )  # a 1:2 split made it look like a fall
    conn.execute(
        "INSERT INTO corporate_action (instrument_id,ex_date,kind,status,num,den,subject,knowledge_time,knowledge_time_source,source,raw_checksum,ingested_at) VALUES (%s,%s,'split','ok',2,1,'t',%s,'ex_date_proxy','nse','x',%s)",
        (iid, AS_OF + timedelta(days=2), NOW, NOW),
    )
    review(conn, iid, "down", 90)
    scoring.score_due(conn, NOW)
    assert row(conn, iid) == (
        None,
        None,
        None,
        True,
    )  # scored, no verdict, never counted right or wrong


def test_scoring_twice_changes_nothing(env):
    conn, repo, x = env
    iid = stock(conn, repo, x, "AAA", [100, 101, 102, 103, 104, 103])
    review(conn, iid, "up", 70)
    assert scoring.score_due(conn, NOW) == 1 and scoring.score_due(conn, NOW) == 0


def test_the_record_counts_calls_that_were_scored_and_splits_them_by_how_sure_the_model_was(env):
    conn, repo, x = env
    for k, (direction, conf, ret_to) in enumerate(
        [("up", 40, 104), ("up", 55, 90), ("up", 70, 106), ("up", 90, 108), ("down", 90, 110)]
    ):
        iid = stock(conn, repo, x, f"S{k}", [100, 100, 100, 100, 100, ret_to])
        review(conn, iid, direction, conf)
    unscored = stock(conn, repo, x, "NEW", [100])
    review(conn, unscored, "up", 99, as_of=AS_OF + timedelta(days=14))
    scoring.score_due(conn, NOW)
    rec = scoring.record(conn, "m")
    assert (
        (rec["reviews"], rec["scored"], rec["hits"]) == (6, 5, 3)
    )  # the three confident-and-right ones: +4%, +6%, +8% called up; -10% called up and +10% called down are wrong
    assert rec["hit_rate_pct"] == pytest.approx(60.0)
    assert {b["label"]: (b["scored"], b["hits"]) for b in rec["by_confidence"]} == {
        "under 50": (1, 1),
        "50 to 69": (1, 0),
        "70 and over": (3, 2),
    }
    assert rec["unproven"] is True  # five calls are not a record
    assert scoring.record(conn, "other")["scored"] == 0
