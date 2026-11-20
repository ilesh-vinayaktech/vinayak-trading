# ruff: noqa: E501
"""The rank signal against a real database: a stored model is read back only while its hash and features match; the daily run trains each year's model
once (on rows before 1 January less 22 sessions), calls every day with it, holds at most 20 and carries the portfolio forward; it waits for the Nifty 500
close and a US fetch made after the US session; it catches up newly loaded days with the features of the short window and never calls a day twice."""

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.market import rank_signal as rs

pytestmark = pytest.mark.integration
P = {"min_data_in_leaf": 20, "num_threads": 2}  # small leaves: the test data is small
INSERT_KITE = "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s, %s::date + time '03:45', %s, %s, %s, %s, %s, NULL, 'kite', 1, now())"


def seed(conn, n_days: int = 700, n_stocks: int = 34, first: str = "2018-01-01", seed_: int = 3):
    """Random-walk Kite bars for `n_stocks` stocks on weekdays from `first`, the index and US closes the features read, and a US fetch stamped after
    the last session's US close. Returns (ids, days)."""
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = [repo.add_instrument(x, f"R{i:02d}") for i in range(n_stocks)]
    rng = np.random.default_rng(seed_)
    days = list(pd.bdate_range(first, periods=n_days).date)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.02, size=(n_days, n_stocks)), axis=0))
    rows = []
    for j, iid in enumerate(ids):
        for i, d in enumerate(days):
            c = float(close[i, j])
            o = c * (1 + float(rng.normal(0, 0.004)))
            rows.append(
                (iid, d, o, max(o, c) * 1.005, min(o, c) * 0.995, c, float(rng.uniform(1e6, 3e6)))
            )
    with conn.cursor() as cur:
        cur.executemany(INSERT_KITE, rows)
        mdays = list(pd.bdate_range(pd.Timestamp(first) - pd.Timedelta(days=400), days[-1]).date)
        lvl = 100 * np.exp(
            np.cumsum(rng.normal(0, 0.01, size=(len(mdays), len(rs.MARKET) + len(rs.US))), axis=0)
        )
        cur.executemany(
            "INSERT INTO index_bar_1d (exchange, symbol, trade_date, open, high, low, close, token, ingested_at) VALUES ('NSE', %s, %s, %s, %s, %s, %s, 1, now())",
            [
                (s, d, float(lvl[i, k]), float(lvl[i, k]), float(lvl[i, k]), float(lvl[i, k]))
                for k, s in enumerate(rs.MARKET)
                for i, d in enumerate(mdays)
            ],
        )
        cur.executemany(
            "INSERT INTO global_daily (symbol, day, close, source, ingested_at) VALUES (%s, %s, %s, 'test', %s)",
            [
                (s, d, float(lvl[i, len(rs.MARKET) + k]), after_us(days[-1]))
                for k, s in enumerate(rs.US)
                for i, d in enumerate(mdays)
            ],
        )
    return ids, days


def after_us(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), rs.US_CLOSE_SEEN, rs.IST) + timedelta(
        minutes=5
    )


def test_a_stored_model_is_read_back_only_while_its_hash_and_features_match(conn):
    migrate(conn)
    t = pd.DataFrame(
        np.random.default_rng(0).normal(size=(400, len(rs.FEATURES))), columns=list(rs.FEATURES)
    ).assign(d=pd.Timestamp("2020-01-01"), iid=1, q=np.random.default_rng(1).uniform(size=400))
    model, n = rs.fit(t, pd.Timestamp("2021-01-01"), P, rounds=3)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    v = rs.save_model(conn, model, 2026, date(2025, 11, 28), n, now)
    assert v == "rank1-2026"
    np.testing.assert_allclose(
        rs.load_model(conn, v).predict(t[list(rs.FEATURES)].to_numpy()),
        model.predict(t[list(rs.FEATURES)].to_numpy()),
    )
    conn.execute("UPDATE rank_signal_model SET sha256='bad' WHERE version=%s", (v,))
    with pytest.raises(ValueError, match="hash"):
        rs.load_model(conn, v)
    conn.execute(
        "UPDATE rank_signal_model SET sha256=encode(sha256(payload), 'hex'), features=%s WHERE version=%s",
        (["a"], v),
    )
    with pytest.raises(ValueError, match="other features"):
        rs.load_model(conn, v)
    with pytest.raises(KeyError):
        rs.load_model(conn, "rank1-1999")


def test_the_daily_run_trains_each_years_model_once_and_calls_every_day_with_it(conn):
    _, days = seed(conn)
    now = after_us(days[-1])
    out = rs.nightly(conn, now, score_from=date(2019, 1, 1), params=P)
    assert out.status == "scored", out.detail
    models = dict(
        conn.execute("SELECT scores_year, train_before FROM rank_signal_model").fetchall()
    )
    assert set(models) == {2019, 2020}
    for y, before in models.items():
        assert before < date(y, 1, 1) - timedelta(days=28)  # 22 sessions before the year
    got = conn.execute(
        "SELECT DISTINCT extract(year FROM day)::int, model_version FROM rank_signal"
    ).fetchall()
    assert all(v == rs.version_of(y) for y, v in got)
    held = conn.execute(
        "SELECT day, count(*) FILTER (WHERE in_position) FROM rank_signal GROUP BY day"
    ).fetchall()
    assert max(n for _, n in held) == rs.MAX_POSITIONS
    assert rs.nightly(conn, now, params=P).status == "up_to_date"
    assert conn.execute("SELECT count(*) FROM rank_signal_model").fetchone()[0] == 2


def test_the_newest_day_waits_for_the_nifty_500_close_and_the_us_close(conn):
    _, days = seed(conn)
    last = days[-1]
    early = datetime.combine(last + timedelta(days=1), rs.US_CLOSE_SEEN, rs.IST) - timedelta(
        hours=1
    )
    out = rs.nightly(conn, early, params=P)
    assert out.status == "waiting" and "US close" in out.detail
    conn.execute(
        "UPDATE global_daily SET ingested_at = %s", (early,)
    )  # fetched before the US session ended
    assert rs.nightly(conn, after_us(last), params=P).status == "waiting"
    conn.execute("UPDATE global_daily SET ingested_at = %s", (after_us(last),))
    conn.execute("DELETE FROM index_bar_1d WHERE symbol='NIFTY 500' AND trade_date=%s", (last,))
    out = rs.nightly(conn, after_us(last), params=P)
    assert out.status == "waiting" and "Nifty 500" in out.detail
    assert conn.execute("SELECT count(*) FROM rank_signal").fetchone()[0] == 0


def test_new_days_are_caught_up_and_the_portfolio_carries_over(conn):
    _, days = seed(conn)
    cut = days[-5]
    held_back = conn.execute(
        "SELECT instrument_id, (ts AT TIME ZONE 'UTC')::date, open, high, low, close, volume FROM bar_1d WHERE source='kite' AND ts >= %s::date",
        (cut,),
    ).fetchall()
    conn.execute("DELETE FROM bar_1d WHERE source='kite' AND ts >= %s::date", (cut,))
    assert (
        rs.nightly(conn, after_us(days[-1]), score_from=date(2019, 1, 1), params=P).status
        == "scored"
    )
    newest = conn.execute("SELECT max(day) FROM rank_signal").fetchone()[0]
    before = dict(
        conn.execute(
            "SELECT instrument_id, entry_day FROM rank_signal WHERE day=%s AND in_position",
            (newest,),
        ).fetchall()
    )
    with conn.cursor() as cur:
        cur.executemany(INSERT_KITE, held_back)  # the held-back days arrive
    out = rs.nightly(conn, after_us(days[-1]), params=P)
    assert out.status == "scored" and "5 days" in out.detail
    first_new = conn.execute(
        "SELECT min(day) FROM rank_signal WHERE day > %s", (newest,)
    ).fetchone()[0]
    rows = dict(
        (i, (a, e))
        for i, a, e in conn.execute(
            "SELECT instrument_id, action, entry_day FROM rank_signal WHERE day=%s", (first_new,)
        ).fetchall()
    )
    for iid, entry in before.items():
        action, e = rows[iid]
        assert action in (
            "HOLD",
            "WATCH",
            "SELL",
        )  # a stock held the day before is never bought again
        assert action == "SELL" or e == entry  # and a held one keeps its entry day
    for iid, (action, _) in rows.items():
        if action == "BUY":
            assert iid not in before


def test_a_catch_up_scores_the_same_as_one_run_over_the_whole_history(conn):
    _, days = seed(conn)
    now = after_us(days[-1])
    held_back = conn.execute(
        "SELECT instrument_id, (ts AT TIME ZONE 'UTC')::date, open, high, low, close, volume FROM bar_1d WHERE source='kite' AND ts >= %s::date",
        (days[-3],),
    ).fetchall()
    conn.execute("DELETE FROM bar_1d WHERE source='kite' AND ts >= %s::date", (days[-3],))
    rs.nightly(conn, now, score_from=date(2019, 1, 1), params=P)
    with conn.cursor() as cur:
        cur.executemany(INSERT_KITE, held_back)
    assert rs.nightly(conn, now, params=P).status == "scored"  # the features of the short window
    q = "SELECT (day, instrument_id)::text, score FROM rank_signal WHERE day >= %s AND score IS NOT NULL"
    short = dict(conn.execute(q, (days[-3],)).fetchall())
    assert short
    conn.execute("DELETE FROM rank_signal WHERE day >= %s", (days[-3],))
    whole = rs.build_table(
        rs.load_bars(conn, rs.HISTORY_FROM, days[-1]),
        rs.load_market(conn, rs.HISTORY_FROM, days[-1]),
    )
    sc = rs.score(
        rs.load_model(conn, rs.version_of(days[-1].year)), whole[whole.d >= pd.Timestamp(days[-3])]
    )
    full = {f"({d.date()},{i})": float(v) for d, i, v in zip(sc.day, sc.iid, sc.score, strict=True)}
    assert short.keys() == full.keys() and all(
        short[k] == pytest.approx(full[k], abs=1e-6) for k in short
    )


def test_the_backfill_makes_the_history_again_from_a_day(conn):
    _, days = seed(conn)
    now = after_us(days[-1])
    rs.nightly(conn, now, score_from=date(2019, 1, 1), params=P)
    n = conn.execute("SELECT count(*) FROM rank_signal").fetchone()[0]
    out = rs.backfill(conn, date(2020, 6, 1), now, params=P)
    assert (
        out.status == "scored"
        and conn.execute("SELECT count(*) FROM rank_signal").fetchone()[0] == n
    )


def test_nothing_to_call_is_reported_not_raised(conn):
    migrate(conn)
    now = datetime(2026, 11, 20, 6, 0, tzinfo=UTC)
    assert rs.nightly(conn, now, params=P).status == "no_bars"
    _, days = seed(
        conn, n_days=120, first="2019-01-01"
    )  # too few bars for any stock to be in the universe
    assert rs.nightly(conn, after_us(days[-1]), params=P).status == "too_little_history"
    assert conn.execute("SELECT count(*) FROM rank_signal").fetchone()[0] == 0
