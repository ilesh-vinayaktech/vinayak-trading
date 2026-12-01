# ruff: noqa: E501
"""Is the live and news data actually arriving? (the portal's Data Health page and the `live-data-check` job)

The price-bar freshness check and the job-ran-recently check already exist; they cannot see the feeds added since: the live index quotes and minute bars, the news feed, the Laya scoring of
headlines, the baseline the live market zone starts from, and the index constituent lists. Each rule here says what is wrong in one sentence, or nothing. A rule that depends on the market being
open only applies while the equity feed itself is live (so a holiday or a stopped feed is the feed check's business, not a stack of derived alarms)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

import psycopg

from algo.data.global_markets import us_holiday
from algo.live.bar_store import read_status
from algo.live.index_store import TRACKED
from algo.live.market_calendar import IST, windows_for
from algo.market import forecast, live_zone, range_forecast

INDEX_QUOTE_MAX_AGE = timedelta(minutes=2)
INDEX_BAR_MAX_AGE = timedelta(
    minutes=4
)  # a minute bar is stored a few seconds after its minute ends
MIN_INDEX_SHARE = (
    0.8  # of the followed indices, this share must have a quote while the feed is live
)
NEWS_MAX_AGE = timedelta(
    hours=8
)  # the newest headline's publication time: the feeds publish all day
LAYA_WAIT = timedelta(
    minutes=30
)  # a headline may wait this long for the model before it is a problem
LISTS_MAX_AGE_DAYS = 14  # the constituent lists are captured weekly
ACTIONS_MAX_AGE_DAYS = 4  # the corporate-actions window and the board-meetings list are fetched every weekday evening: a weekend plus one missed day
BASELINE_FROM = time(8, 30)  # on a trading day, the live zone's baseline should exist from here
US_BY = time(
    8, 52
)  # the US closes and GIFT Nifty's 08:45 reading are loaded by the morning jobs just before this
FORECASTS_BY = time(
    9, 5
)  # the morning direction forecasts (08:50) and the range forecast (08:55) should exist from here
RANK_SIGNAL_BY = time(
    9, 30
)  # the rank-signal-morning job (08:57) calls the last session before the open; allow it its retries
RISE_ODDS_BY = time(22, 30)  # the market-zone job (21:45) scores the day's rise odds; allow it time
FII_BY = time(21, 30)  # NSE's participant open-interest file is polled until 21:20 IST


@dataclass(frozen=True)
class Problem:
    level: str  # attention | down
    text: str


def _age(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    return (
        f"{minutes} min"
        if minutes < 120
        else f"{minutes // 60} h"
        if minutes < 48 * 60
        else f"{minutes // 1440} d"
    )


def _feed_is_live(conn: psycopg.Connection, now: datetime) -> bool:
    feed = read_status(conn)
    last = feed["last_tick_at"] if feed else None
    return bool(
        feed
        and feed["state"] == "CONNECTED"
        and last is not None
        and now - last <= timedelta(seconds=60)
    )


def problems(
    conn: psycopg.Connection, now: datetime, lake: Path = Path("data/lake")
) -> list[Problem]:
    out: list[Problem] = []
    if _feed_is_live(conn, now):
        newest = conn.execute(
            "SELECT max(updated_at), count(*) FILTER (WHERE updated_at >= %s) FROM index_live_quote",
            (now - INDEX_QUOTE_MAX_AGE,),
        ).fetchone()
        assert newest is not None
        quoted = newest[1]
        if newest[0] is None or quoted < MIN_INDEX_SHARE * len(TRACKED):
            out.append(
                Problem(
                    "attention",
                    f"Only {quoted} of {len(TRACKED)} indices have a live quote while the market feed is running: the index cards, sector prices and the live market zone are going stale (restart the feed so it picks the indices up).",
                )
            )
        bar = conn.execute("SELECT max(ts) FROM index_bar_1m").fetchone()
        trading = any(  # the feed also ticks in the pre-open and for a few minutes after the close, when no bar is due
            start + INDEX_BAR_MAX_AGE <= now < end
            for start, end in windows_for(conn, now.astimezone(IST).date())
        )
        if (
            trading
            and bar
            and bar[0] is not None
            and now - bar[0] > INDEX_BAR_MAX_AGE
            and quoted > 0
        ):
            out.append(
                Problem(
                    "attention",
                    f"The newest index minute bar is {_age(now - bar[0])} old while the feed is running: index minutes are not being stored.",
                )
            )
    story = conn.execute("SELECT max(published_at) FROM news_item").fetchone()
    if story and story[0] is not None and now - story[0] > NEWS_MAX_AGE:
        out.append(
            Problem(
                "attention",
                f"No new headline for {_age(now - story[0])}: the news job may have stopped, or every feed is failing.",
            )
        )
    waiting = conn.execute(
        "SELECT count(*) FROM news_item WHERE laya_sentiment IS NULL AND published_at >= %s AND first_seen_at < %s",
        (now - timedelta(hours=24), now - LAYA_WAIT),
    ).fetchone()
    if waiting and waiting[0] > 0:
        n = waiting[0]
        out.append(
            Problem(
                "attention",
                f"{n} headline{'s have' if n != 1 else ' has'} waited over {int(LAYA_WAIT.total_seconds() // 60)} min for the Laya model and still show the keyword reading: is the model installed (tools/laya)?",
            )
        )
    local = now.astimezone(IST)
    today = local.date()
    if local.weekday() < 5 and local.time() >= BASELINE_FROM:
        last = live_zone.last_bar(conn, today)
        have = conn.execute("SELECT max(last_bar) FROM breadth_baseline").fetchone()
        if last is not None and (have is None or have[0] is None or have[0] < last):
            out.append(
                Problem(
                    "attention",
                    f"The live market zone has no baseline for the last trading day ({last}): it will show the nightly snapshot until the market-zone job (or refresh_baseline) runs.",
                )
            )
    if local.weekday() < 5 and local.time() >= RISE_ODDS_BY:
        newest_bar = conn.execute(
            "SELECT max((ts AT TIME ZONE 'Asia/Kolkata')::date) FROM bar_1d WHERE source='nse' AND series='EQ'"
        ).fetchone()
        scored = conn.execute("SELECT max(day) FROM rise_odds").fetchone()
        if (
            scored and scored[0] and newest_bar and newest_bar[0] and scored[0] < newest_bar[0]
        ):  # quiet until the scores have ever been made
            out.append(
                Problem(
                    "attention",
                    f"The rise odds are a day behind: the newest bars are {newest_bar[0]} but the newest scores are {scored[0]} (the market-zone job's build_rise_odds.py step; it trains a new model about every six weeks, which takes minutes).",
                )
            )
    if (
        local.weekday() < 5 and local.time() >= RISE_ODDS_BY
    ):  # the hold signal is scored by the same job, from the Kite bars
        newest_kite = conn.execute(
            "SELECT max((ts AT TIME ZONE 'Asia/Kolkata')::date) FROM bar_1d WHERE source='kite'"
        ).fetchone()
        made = conn.execute("SELECT max(day) FROM hold_signal").fetchone()
        if (
            made and made[0] and newest_kite and newest_kite[0] and made[0] < newest_kite[0]
        ):  # quiet until it has ever been made
            out.append(
                Problem(
                    "attention",
                    f"The hold signal is a day behind: the newest Kite bars are {newest_kite[0]} but the newest signals are {made[0]} (the market-zone job's build_hold_signal.py step; a new year's model is trained on the first night of the year, which takes minutes).",
                )
            )
    if (
        local.weekday() < 5 and local.time() >= RANK_SIGNAL_BY
    ):  # the rank signal for a session is made the next morning: it should cover every Kite session before today
        due = conn.execute(
            "SELECT max((ts AT TIME ZONE 'Asia/Kolkata')::date) FROM bar_1d WHERE source='kite' AND ts < %s::date - interval '6 hours'",
            (today,),
        ).fetchone()
        made = conn.execute("SELECT max(day) FROM rank_signal").fetchone()
        if (
            made and made[0] and due and due[0] and made[0] < due[0]
        ):  # quiet until it has ever been made
            out.append(
                Problem(
                    "attention",
                    f"The rank signal is behind: the last session with Kite bars is {due[0]} but the newest signals are {made[0]} (the rank-signal-morning job's build_rank_signal.py step; it waits for the US close and the Nifty 500 close, and a new year's model is trained on the first morning of the year).",
                )
            )
    if (
        windows_for(conn, today) and conn.execute("SELECT 1 FROM global_daily LIMIT 1").fetchone()
    ):  # the overnight forecasts are in use
        out += _overnight_problems(conn, local)
    newest_list = _newest_list_day(lake)
    if newest_list is not None and (today - newest_list).days > LISTS_MAX_AGE_DAYS:
        out.append(
            Problem(
                "attention",
                f"The index constituent lists are {(today - newest_list).days} days old (captured weekly by constituents-weekly): the stocks shown inside an index may be out of date.",
            )
        )
    for dataset, job, what in (
        (
            "corporate_actions_window",
            "corporate-actions-daily",
            "announced ex-dates (dividends, splits, bonuses)",
        ),
        ("board_meetings", "board-meetings-daily", "announced results and board meetings"),
    ):
        got = _newest_day(lake / "raw/nse" / dataset)
        if got is not None and (today - got).days > ACTIONS_MAX_AGE_DAYS:
            out.append(
                Problem(
                    "attention",
                    f"The newest {dataset.replace('_', ' ')} download is {(today - got).days} days old ({job} has not succeeded): the {what} shown beside orders and on stock pages may be missing or out of date.",
                )
            )
    return out


def _overnight_problems(conn: psycopg.Connection, local: datetime) -> list[Problem]:
    """On a trading day: are the US closes and GIFT Nifty in before the open, and were the morning forecasts (direction, candidate, expected range) made? Each rule waits until the time its job should have run."""
    out: list[Problem] = []
    today, now_t = local.date(), local.time()
    last_weekday = today - timedelta(days=1)
    while last_weekday.weekday() >= 5:
        last_weekday -= timedelta(days=1)
    expected_us = last_weekday
    while expected_us.weekday() >= 5 or us_holiday(expected_us):
        expected_us -= timedelta(days=1)
    if now_t >= US_BY:
        for symbol, name in (("SP500", "S&P 500"), ("VIXUS", "US VIX")):
            row = conn.execute(
                "SELECT max(day) FROM global_daily WHERE symbol=%s AND day < %s", (symbol, today)
            ).fetchone()
            if (
                row is None or row[0] is None or row[0] < expected_us
            ):  # newer is fine: Yahoo can give a VIX row on a US holiday
                out.append(
                    Problem(
                        "attention",
                        f"The {name} close for the US session of {expected_us} is not in (newest {row[0] if row else 'none'}): the morning forecasts cannot use it (ingest_global.py yahoo).",
                    )
                )
        if (
            conn.execute(
                "SELECT 1 FROM global_daily WHERE symbol='GIFT0845' AND day=%s", (today,)
            ).fetchone()
            is None
        ):
            out.append(
                Problem(
                    "attention",
                    f"GIFT Nifty's 08:45 reading for {today} is not in: the Outlook shows no indication (ingest_global.py gift needs a valid Kite session).",
                )
            )
    if now_t >= FORECASTS_BY:
        for product in ("morning", "morning7"):
            made = conn.execute(
                "SELECT 1 FROM prediction_log WHERE live AND model_version=%s AND subject='MARKET' AND (made_at AT TIME ZONE 'Asia/Kolkata')::date=%s LIMIT 1",
                (forecast.version(product), today),
            ).fetchone()
            if made is None:
                out.append(
                    Problem(
                        "attention",
                        f"The {product} direction forecast ({forecast.version(product)}) was not made this morning: run build_predictions.py --product {product} before the open (the morning7 candidate only counts pairs when both are made).",
                    )
                )
        if (
            not us_holiday(
                last_weekday
            )  # range-ridge-v1 makes none after a US holiday, by its spec
            and conn.execute(
                "SELECT 1 FROM range_forecast_log WHERE model_version=%s AND (made_at AT TIME ZONE 'Asia/Kolkata')::date=%s LIMIT 1",
                (range_forecast.VERSION, today),
            ).fetchone()
            is None
        ):
            out.append(
                Problem(
                    "attention",
                    f"The expected-range forecast ({range_forecast.VERSION}) was not made this morning: run build_range_forecast.py before the open, after the previous evening's index candles are loaded (it makes none once the market has opened).",
                )
            )
    fii = conn.execute("SELECT max(day) FROM fii_index_futures_oi").fetchone()
    if now_t >= FII_BY and fii is not None and fii[0] is not None and fii[0] < today:
        out.append(
            Problem(
                "attention",
                f"FII index-futures open interest for {today} is not in (newest {fii[0]}): the FII positioning signal is a day behind (the nse-deals-fiidii job).",
            )
        )
    return out


def _newest_day(folder: Path) -> date | None:
    days = sorted(folder.glob("dt=*"))
    return date.fromisoformat(days[-1].name[3:]) if days else None


def _newest_list_day(lake: Path) -> date | None:
    return _newest_day(lake / "raw/niftyindices/nifty50_list")
