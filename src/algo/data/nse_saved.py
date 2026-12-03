# ruff: noqa: E501
"""Load NSE pages a person saved from their own browser (NSE refused the scheduled client with 403 from 2026-12-03). Same parsers, tables and lake datasets as the daily jobs."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import psycopg

from algo.data import board_meetings, nse_intel
from algo.data.corporate_actions import API, load_window, new_unresolved, review_keys
from algo.data.lake import LocalLake

MAX_AGE = timedelta(days=1)  # actions and meetings replace the upcoming tables whole


def links(today: date) -> list[str]:
    ahead = f"{today + timedelta(days=120):%d-%m-%Y}"
    return [
        nse_intel.FII_DII_URL,
        f"{API}?index=equities&from_date={today - timedelta(days=14):%d-%m-%Y}&to_date={ahead}",
        f"{board_meetings.URL}?index=equities&from_date={today:%d-%m-%Y}&to_date={ahead}",
    ]


def _dataset(raw: bytes) -> str:
    try:
        keys = set(json.loads(raw)[0])
    except (ValueError, LookupError, TypeError):
        keys = set()
    for dataset, wanted in (
        ("fii_dii", {"category", "buyValue"}),
        ("corporate_actions_window", {"symbol", "subject", "exDate"}),
        ("board_meetings", {"bm_symbol", "bm_date"}),
    ):
        if wanted <= keys:
            return dataset
    raise ValueError("not a saved NSE page (FII/DII, corporate actions or board meetings)")


def load_saved(
    conn: psycopg.Connection, lake: LocalLake, raw: bytes, saved_at: datetime, now: datetime
) -> str:
    """ponytail: a file saved from a narrower date range than `links` gives would shrink the upcoming list until the next full load."""
    dataset, today = _dataset(raw), now.date()
    if dataset != "fii_dii" and now - saved_at > MAX_AGE:
        raise ValueError(f"{dataset}: file is older than a day, save the page again")
    url = links(today)[("fii_dii", "corporate_actions_window", "board_meetings").index(dataset)]
    m = lake.put("nse", dataset, today, raw, url=url, fetched_at=saved_at)
    if dataset == "fii_dii":
        rows = nse_intel.parse_fii_dii(raw)
        return f"{dataset}: {len(rows)} rows, {nse_intel.store_fii_dii(conn, rows, now)} new"
    if dataset == "board_meetings":
        stored, unknown = board_meetings.load(conn, raw, today, now)
        return f"{dataset}: stored={stored} unknown symbols={len(unknown)}"
    before = review_keys(conn)
    r = load_window(conn, raw, today, m.checksum, now)
    review = "".join(
        f"\n  to review: {sym} {kind} ex {ex}" for sym, ex, kind, _ in new_unresolved(conn, before)
    )
    return f"{dataset}: inserted={r.inserted} unchanged={r.unchanged} upcoming={r.upcoming} unknown symbols={len(r.unknown_symbols)}{review}"
