"""The book as one portfolio, from the database: returns of each holding and of the Nifty 500 over the last year, split days left out, sectors by instrument."""

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.portfolio import risk_book

pytestmark = pytest.mark.integration
TODAY = date(2026, 11, 20)
NOW = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
N = 120


def days():
    d, out = TODAY, []
    while len(out) < N:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    ids = {s: repo.add_instrument(x, s) for s in ("AAA", "BBB", "NEW")}
    rng = np.random.default_rng(5)
    market = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, N)))
    series = {
        "AAA": market * np.exp(rng.normal(0, 0.002, N)),
        "BBB": 100 * np.exp(np.cumsum(rng.normal(0, 0.012, N))),
    }
    for k, d in enumerate(days()):
        conn.execute(
            "INSERT INTO index_bar_1d (exchange, symbol, trade_date, open, high, low, close, token, ingested_at) VALUES ('NSE','NIFTY 500',%s,1,1,1,%s,1,%s)",
            (d, float(market[k]), NOW),
        )
        for sym, s in series.items():
            conn.execute(
                "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s,%s::date + time '03:45',1,1,1,%s,1000,'EQ','nse',1,now())",
                (ids[sym], d, float(s[k])),
            )
    conn.execute(
        "INSERT INTO instrument_sector (instrument_id, sector, effective_from, source_sha256, ingested_at) VALUES (%s,'IT',%s,'x',now())",
        (ids["AAA"], date(2026, 1, 1)),
    )
    return conn, ids


def test_a_holding_that_tracks_the_market_has_beta_near_one_and_the_sector_comes_from_its_instrument(
    env,
):
    conn, ids = env
    out = risk_book.build(conn, TODAY, {"AAA": 50_000.0}, {"AAA": ids["AAA"]}, 0.0)
    assert out["beta"] == pytest.approx(1.0, abs=0.1) and out["days"] > 100
    assert out["sectors"] == [{"sector": "IT", "pct": pytest.approx(100.0)}]


def test_cash_a_holding_with_no_bars_and_one_with_no_instrument_are_handled_not_dropped(env):
    conn, ids = env
    out = risk_book.build(
        conn,
        TODAY,
        {"AAA": 30_000.0, "NEW": 10_000.0, "GHOST": 10_000.0},
        {"AAA": ids["AAA"], "NEW": ids["NEW"], "GHOST": None},
        50_000.0,
    )
    assert out["cash_pct"] == pytest.approx(50.0)
    assert out["missing_history"] == [
        "GHOST",
        "NEW",
    ]  # no prices to measure: named, left out of beta and volatility, still counted in the weights
    assert out["top"] == {"symbol": "AAA", "pct": pytest.approx(30.0)} and out["beta"] is not None
    assert {s["sector"] for s in out["sectors"]} == {"IT", "Unclassified"}


def test_a_split_day_in_the_prices_is_left_out_of_the_returns(env):
    conn, ids = env
    k = days()[60]
    conn.execute(
        "UPDATE bar_1d SET close = close / 5 WHERE instrument_id=%s AND ts >= %s::date",
        (ids["BBB"], k),
    )  # an unadjusted 1:5 split: a 80% one-day fall that was never a loss
    out = risk_book.build(conn, TODAY, {"BBB": 10_000.0}, {"BBB": ids["BBB"]}, 0.0)
    assert out["days"] == N - 2  # N prices give N-1 returns, and the split day has none
    assert out["volatility_pct"] < 60  # a real 80% drop would push yearly volatility far above this


def test_an_empty_book_is_all_cash(env):
    conn, _ = env
    out = risk_book.build(conn, TODAY, {}, {}, 1000.0)
    assert out["cash_pct"] == 100.0 and out["top"] is None
