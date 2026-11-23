# ruff: noqa: E501
"""The facts a review is built from: public market data about one stock, from the database, and nothing else."""

import json
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from psycopg.types.json import Jsonb

from algo.ai_review import facts, prompt
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
LAST = date(2026, 11, 23)


def sessions(n):
    d, out = LAST, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    aaa, bare = repo.add_instrument(x, "AAA"), repo.add_instrument(x, "BARE")
    rng = np.random.default_rng(2)
    close = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.01, 90)))
    for k, d in enumerate(sessions(90)):
        c = float(close[k])
        conn.execute(
            "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s,%s::date + time '03:45',%s,%s,%s,%s,%s,'EQ','nse',1,now())",
            (aaa, d, c * 0.995, c * 1.01, c * 0.99, c, 1_000_000 + k),
        )
    conn.execute(
        "INSERT INTO screener_snapshot (instrument_id, as_of, row, built_at) VALUES (%s,%s,%s,now())",
        (
            aaa,
            LAST,
            Jsonb(
                {
                    "symbol": "AAA",
                    "pe": 18.5,
                    "roe": 15.2,
                    "rsi_14": 61.234,
                    "price_vs_sma50": 3.1,
                    "net_npa": None,
                    "email": "x@y.z",
                    "qty": 5,
                    "score": 55.0,
                }
            ),
        ),
    )
    conn.execute(
        "INSERT INTO news_item (item_id, source, title, url, published_at, first_seen_at, sentiment, hits, symbols) VALUES ('a','feed','Aaa wins a big order',%s,%s,%s,0.5,1,%s)",
        ("https://ex.com/a", NOW - timedelta(days=1), NOW, ["AAA"]),
    )
    conn.execute(
        "INSERT INTO news_item (item_id, source, title, url, published_at, first_seen_at, sentiment, hits, symbols) VALUES ('b','feed','Old news',%s,%s,%s,0.1,1,%s)",
        ("https://ex.com/b", NOW - timedelta(days=30), NOW, ["AAA"]),
    )
    conn.execute(
        "INSERT INTO news_item (item_id, source, title, url, published_at, first_seen_at, sentiment, hits, symbols) VALUES ('c','feed','Other firm news',%s,%s,%s,0.1,1,%s)",
        ("https://ex.com/c", NOW - timedelta(days=1), NOW, ["ZZZ"]),
    )
    return conn, aaa, bare


def test_a_stock_gives_its_bars_levels_risk_and_only_the_screener_fields_we_chose_to_share(env):
    conn, aaa, _ = env
    f = facts.gather(conn, aaa, NOW)
    assert (f["symbol"], f["as_of"], f["horizon_days"]) == ("AAA", "2026-11-23", 5)
    assert (
        len(f["bars"]) == facts.BARS
        and f["bars"][-1]["d"] == "2026-11-23"
        and set(f["bars"][-1]) == {"d", "o", "h", "l", "c", "v"}
    )
    assert f["technical"] == {
        "rsi_14": 61.23,
        "price_vs_sma50": 3.1,
    }  # rounded, and only what exists
    assert f["fundamentals"] == {
        "pe": 18.5,
        "roe": 15.2,
    }  # net_npa is None: left out; score, email and qty are not on the share list
    assert "supports" in f["levels"] and "state" in f["levels"] and f["risk"]["atr_pct"] > 0
    prompt.build(f)  # everything it holds is allowed to be sent


def test_headlines_are_this_stocks_and_recent_only(env):
    conn, aaa, _ = env
    assert [h["title"] for h in facts.gather(conn, aaa, NOW)["headlines"]] == [
        "Aaa wins a big order"
    ]  # not the month-old one, not another firm's


def test_nothing_private_can_be_in_the_facts_whatever_the_screener_row_holds(env):
    conn, aaa, _ = env
    text = json.dumps(facts.gather(conn, aaa, NOW))
    for private in ("x@y.z", "email", "qty", "score"):
        assert private not in text


def test_a_stock_with_no_bars_has_no_review_to_make(env):
    conn, _, bare = env
    with pytest.raises(facts.NoData):
        facts.gather(conn, bare, NOW)


def test_the_fingerprint_changes_when_the_data_changes_and_not_otherwise(env):
    conn, aaa, _ = env
    a, b = facts.gather(conn, aaa, NOW), facts.gather(conn, aaa, NOW)
    assert facts.fingerprint(a) == facts.fingerprint(b)
    b["technical"]["rsi_14"] = 70.0
    assert facts.fingerprint(a) != facts.fingerprint(b)
