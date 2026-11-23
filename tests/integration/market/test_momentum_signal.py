# ruff: noqa: E501
"""The momentum x delivery signal against a real database: nothing to score is reported (not raised), the nightly run reads Kite bars with NSE delivery, remakes the whole history and stores it, and a second run
gives exactly the same rows (the table is replaced, never doubled)."""

import numpy as np
import pandas as pd
import pytest

from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.market import momentum_signal as ms

pytestmark = pytest.mark.integration
INSERT_KITE = "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s, %s::date + time '03:45', %s, %s, %s, %s, %s, NULL, 'kite', 1, now())"
INSERT_NSE = "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, delivery_qty, series, source, dataset_version, ingested_at) VALUES (%s, %s::date + time '03:45', 1, 1, 1, 1, %s, %s, 'EQ', 'nse', 1, now())"


def seed(conn, first: str, n_days: int, n_stocks: int = 30, seed_: int = 5):
    """Random-walk Kite bars on weekdays plus an NSE EQ bar a day with a delivery quantity, for `n_stocks` equity stocks. Returns (ids, days)."""
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = [repo.add_instrument(x, f"M{i:02d}") for i in range(n_stocks)]
    rng = np.random.default_rng(seed_)
    days = list(pd.bdate_range(first, periods=n_days).date)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, size=(n_days, n_stocks)), axis=0))
    kite, nse = [], []
    for j, iid in enumerate(ids):
        for i, d in enumerate(days):
            c = float(close[i, j])
            vol = 2_000_000
            kite.append((iid, d, c, c * 1.005, c * 0.995, c, vol))
            nse.append((iid, d, vol, vol * float(rng.uniform(0.2, 0.8))))
    with conn.cursor() as cur:
        cur.executemany(INSERT_KITE, kite)
        cur.executemany(INSERT_NSE, nse)
    return ids, days


def test_nothing_to_score_is_reported_not_raised(conn):
    migrate(conn)
    assert ms.nightly(conn).status == "no_bars"
    seed(conn, "2020-01-01", 100)
    out = ms.nightly(conn)
    assert out.status == "too_little_history" and "100 sessions" in out.detail


def test_the_nightly_run_stores_the_whole_history_and_a_rerun_gives_the_same_rows(conn):
    ids, days = seed(conn, "2018-06-04", 650)
    out = ms.nightly(conn)
    assert out.status == "scored" and str(days[-1]) in out.detail
    rows = conn.execute(
        "SELECT day, instrument_id, action, rank_pct, in_position, entry_day FROM momentum_signal ORDER BY day, instrument_id"
    ).fetchall()
    assert rows and {r[2] for r in rows} <= {"BUY", "HOLD", "SELL"}
    assert min(r[0] for r in rows) >= ms.START and {r[1] for r in rows} <= set(ids)
    assert (
        max(
            conn.execute(
                "SELECT count(*) FROM momentum_signal WHERE in_position GROUP BY day"
            ).fetchall()
        )[0]
        <= ms.SLOTS
    )
    buys = [r for r in rows if r[2] == "BUY"]
    assert buys and all(
        r[3] is not None and r[4] and r[5] == r[0] for r in buys
    )  # a buy has its rank and is dated by its own day
    assert ms.nightly(conn).status == "scored"
    again = conn.execute(
        "SELECT day, instrument_id, action, rank_pct, in_position, entry_day FROM momentum_signal ORDER BY day, instrument_id"
    ).fetchall()
    assert again == rows  # replaced, never doubled


def test_store_replaces_what_was_there(conn):
    ids, _ = seed(conn, "2018-06-04", 300)
    first = pd.DataFrame(
        [
            (
                pd.Timestamp("2020-01-31").date(),
                ids[0],
                "BUY",
                1.9,
                95.0,
                True,
                pd.Timestamp("2020-01-31").date(),
            )
        ],
        columns=ms.COLUMNS,
    )
    assert ms.store(conn, first) == 1
    second = pd.DataFrame(
        [(pd.Timestamp("2020-02-28").date(), ids[1], "SELL", None, None, False, None)],
        columns=ms.COLUMNS,
    )
    assert ms.store(conn, second) == 1
    got = conn.execute(
        "SELECT instrument_id, action, score, rank_pct, in_position, entry_day FROM momentum_signal"
    ).fetchall()
    assert got == [(ids[1], "SELL", None, None, False, None)]
