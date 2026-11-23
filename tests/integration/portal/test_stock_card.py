from datetime import UTC, date, datetime, timedelta

import pytest
from psycopg.types.json import Jsonb

from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.portal import stock_card

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 23, 7, 0, tzinfo=UTC)  # 12:30 IST

SNAPSHOT = {
    "symbol": "AAA", "name": "Aaa Industries Limited", "sector": "Oil Gas", "segment": "large", "market_cap": "1864170.75",
    "chg_1w": "2.82", "chg_1m": "13.94", "chg_3m": "5.07", "chg_6m": "1.31", "chg_1y": "-8.83",
    "pct_from_52w_high": "-12.4", "pct_from_52w_low": "31.0", "rsi_14": "75.2", "adx_14": "38.4",
    "price_vs_sma50": "10.6", "price_vs_sma200": "4.2", "sma50_vs_sma200": "-5.9", "volume_ratio": "0.63",
    "delivery_pct": "49.0", "delivery_vs_avg": "0.97", "turnover_cr": "2709.1", "pe": "22.7", "pe_sector_median": "10.65",
    "pb": "1.97", "ev_ebitda": "10.2", "dividend_yield": "0.44", "roe": "8.7", "roce": "9.1", "operating_margin": "16.0",
    "net_margin": "6.8", "debt_to_equity": "0.41", "interest_coverage": "4.2", "current_ratio": "1.13",
    "latest_period": "2026-09-30", "revenue_growth": "28.6", "profit_growth": "40.6", "eps_growth": "40.7",
    "promoter_pct": "50.44", "promoter_change": "-0.04", "fii_pct": "16.67", "fii_change": "-0.53", "dii_pct": "21.72",
    "mf_pct": "10.31", "score": "53.9", "setup": "Overbought", "score_why": "Strong trend (ADX); Well above its 50-day average",
    "as_of": "2026-11-20",
}  # fmt: skip


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    iid = repo.add_instrument(x, "AAA")
    return conn, iid


def snapshot(conn, iid, day, row):
    conn.execute(
        "INSERT INTO screener_snapshot (instrument_id, as_of, row, built_at) VALUES (%s,%s,%s,%s)",
        (iid, day, Jsonb(row), NOW),
    )


def test_an_unknown_symbol_and_a_stock_with_no_data_are_said_plainly(env):
    conn, iid = env
    assert stock_card.card(conn, "zzz", NOW) == "No instrument ZZZ."
    assert stock_card.card(conn, "aaa", NOW) == "AAA: No price yet."


def test_the_card_gathers_price_trend_value_quality_growth_holding_and_the_platforms_own_view(env):
    conn, iid = env
    conn.execute(
        "INSERT INTO live_quote (instrument_id, ltp, prev_close, day_high, day_low, updated_at) VALUES (%s,102,100,103,99,%s)",
        (iid, NOW),
    )
    snapshot(conn, iid, date(2026, 11, 20), SNAPSHOT)
    conn.execute(
        "INSERT INTO rise_odds_model (version, horizon, train_end, trained_at, n_rows, features, payload, sha256, kind)"
        " VALUES ('v', 5, %s, %s, 1, '{}', '{}', 'x', 'rel')",
        (date(2026, 11, 1), NOW),
    )
    conn.execute(
        "INSERT INTO rise_odds (day, instrument_id, horizon, prob, pct, model_version, kind) VALUES (%s,%s,5,0.62,97.3,'v','rel')",
        (date(2026, 11, 20), iid),
    )
    conn.execute(
        "INSERT INTO corporate_action_upcoming (instrument_id, ex_date, record_date, kind, status, amount, subject, fetched_at)"
        " VALUES (%s,%s,%s,'dividend','ok',0.6,'Interim Dividend',%s)",
        (iid, date(2026, 11, 25), date(2026, 11, 25), NOW),
    )
    conn.execute(
        "INSERT INTO news_item (item_id, source, title, summary, url, published_at, first_seen_at, sentiment, hits, symbols, laya_sentiment)"
        " VALUES ('n1','economictimes','Results beat estimates','','u',%s,%s,0.1,1,'{AAA}',0.6),"
        " ('n2','business-standard','Probe opened','','u',%s,%s,0.0,1,'{AAA}',-0.7),"
        " ('n3','x','Old story','','u',%s,%s,0.5,1,'{AAA}',0.5),"
        " ('n4','x','Other stock','','u',%s,%s,0.5,1,'{BBB}',0.5)",
        (
            NOW - timedelta(hours=2),
            NOW,
            NOW - timedelta(days=1, hours=1),
            NOW,
            NOW - timedelta(days=20),
            NOW,
            NOW,
            NOW,
        ),
    )
    out = stock_card.card(conn, "aaa", NOW)
    for line in (
        "AAA - Aaa Industries Limited",
        "Oil Gas | large cap | market cap Rs 1,864,171 cr",
        "AAA: 102.00 (+2.0% vs previous close 100.00). Day range 99.00 to 103.00. At 23 Nov 12:30 IST.",
        "Returns: 1w +2.8%, 1m +13.9%, 3m +5.1%, 6m +1.3%, 1y -8.8%.",
        "52 weeks: 12% below the high, 31% above the low.",
        "Trend: RSI 75, ADX 38; 10.6% above the 50-day average, 4.2% above the 200-day; the 50-day is below the 200-day.",
        "Activity: volume 0.6x its average, delivery 49% (1.0x its 20-day average), turnover Rs 2,709 cr.",
        "Value: P/E 22.7 (sector median 10.7), P/B 2.0, EV/EBITDA 10.2, dividend yield 0.4%.",
        "Quality: ROE 8.7%, ROCE 9.1%, operating margin 16.0%, net margin 6.8%, debt/equity 0.41, interest cover 4.2x, current ratio 1.13.",
        "Growth (Sep 2026, year on year): revenue +28.6%, profit +40.6%, EPS +40.7%.",
        "Holding: promoter 50.4% (-0.04), FII 16.7% (-0.53), DII 21.7%, mutual funds 10.3%.",
        "Swing score 53.9/100 (Overbought): Strong trend (ADX); Well above its 50-day average.",
        "Rise odds (beat the market in 5 days): 62%, ahead of 97% of stocks (20 Nov).",
        "Coming up: 25 Nov dividend Rs 0.60.",
        "▲ Results beat estimates (economictimes, today)",
        "▼ Probe opened (business-standard, 1d ago)",
        "Fundamentals as filed for Sep 2026; screener as of 20 Nov. Scores and odds are rankings, not forecasts.",
    ):
        assert line in out, line
    assert "Old story" not in out and "Other stock" not in out
    assert len(out) < 4000  # one Telegram message


def test_the_hold_signal_says_what_the_frozen_rule_calls_today(env):
    conn, iid = env
    conn.execute(
        "INSERT INTO live_quote (instrument_id, ltp, updated_at) VALUES (%s,102,%s)", (iid, NOW)
    )
    conn.execute(
        "INSERT INTO hold_signal_model (version, train_end, trained_at, n_rows, features, payload, sha256) VALUES ('hv',%s,%s,1,'{}','\\x00','x')",
        (date(2026, 11, 1), NOW),
    )
    conn.execute(
        "INSERT INTO hold_signal (day, instrument_id, prob, rank_pct, action, in_position, entry_day, model_version) VALUES (%s,%s,0.5,88,'HOLD',true,%s,'hv')",
        (date(2026, 11, 20), iid, date(2026, 11, 12)),
    )
    assert "Hold signal: HOLD, rank 88 of 100, bought 12 Nov." in stock_card.card(conn, "AAA", NOW)
    conn.execute("UPDATE hold_signal SET action='BUY', in_position=false, entry_day=NULL")
    assert "Hold signal: BUY today, rank 88 of 100." in stock_card.card(conn, "AAA", NOW)
    conn.execute("UPDATE hold_signal SET action='NONE'")
    assert "Hold signal: no call, rank 88 of 100." in stock_card.card(conn, "AAA", NOW)


def test_a_card_with_only_a_few_fields_just_leaves_the_rest_out(env):
    conn, iid = env
    conn.execute(
        "INSERT INTO live_quote (instrument_id, ltp, updated_at) VALUES (%s,102,%s)", (iid, NOW)
    )
    snapshot(
        conn, iid, date(2026, 11, 20), {"symbol": "AAA", "name": "Aaa", "pe": "12.3", "roe": None}
    )
    out = stock_card.card(conn, "AAA", NOW)
    assert "Value: P/E 12.3." in out
    for gone in (
        "Returns:",
        "Trend:",
        "Quality:",
        "Growth",
        "Holding:",
        "Rise odds",
        "Hold signal",
        "Coming up",
        "News",
    ):
        assert gone not in out
