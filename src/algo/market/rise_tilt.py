# ruff: noqa: E501
"""The rise-odds basket, rule D: a BUY / HOLD / SELL call per stock from the stored rise odds (algo.market.rise_odds), frozen on 2026-11-22. Research: scripts/study_rise_odds_tilt.py.

The rule. On the FIRST session of each ISO week, after the close, hold the stocks whose rise-odds rank (0-100 among the day's scored liquid stocks) is 95 or more, and keep a stock already held while its
rank stays at 80 or more (the buffer); a held stock that is no longer scored, or has fallen under 80, is sold. Equal weight, long only, filled at the next open. Nothing is decided on the other days.

Evidence, stated plainly. Development data only, 2021-01..2024-12, scores made by a model trained on earlier years (walk-forward), costs 0.2015% a side: this rule's CAGR was +34.8% (Sharpe 1.75, max drawdown -27%) against
+29.0% (Sharpe 1.49) for the equal-weight basket of the same scored stocks rebalanced weekly at the same cost; the monthly excess return over that basket was +0.36% with a 98.75% interval of -0.37% to +1.09%, so it is
NOT statistically separable from the basket. It trades about 30 times its size a year: at DOUBLE the cost it loses (+19.6% against +27.4%). Charges depend on the order size (a Rs 2,200 sell costs 0.8% in charges,
a Rs 20,000 one 0.18%), so it only makes sense with about Rs 20,000 or more a position: it holds about 70 stocks (35 to 99 on the dev database), i.e. about Rs 20 lakh. 2022 was flat. The 2025-26 holdout was NOT read, and could not be independent: the rise-odds
model itself was built after 2024-26 results were seen (TODO holdout audit). This is a lead being paper traded, not a validated strategy. Nothing here reads the system clock."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd
import psycopg

from algo.market.rise_odds import Outcome

RULE_VERSION = "tilt1"
BUY_PCT = 95.0  # a stock enters the basket at this rank or more
KEEP_PCT = 80.0  # and stays while it keeps at least this rank
COLUMNS = ["day", "instrument_id", "action", "pct", "in_position", "entry_day"]


def week_starts(days: Sequence[date]) -> list[bool]:
    """For the sorted trading `days`: True on the first session of each ISO week (the day a decision is made), and on the first day of the series."""
    out: list[bool] = []
    prev: tuple[int, int] | None = None
    for d in days:
        key = d.isocalendar()[:2]
        out.append(key != prev)
        prev = key
    return out


def target_set(pct: Mapping[int, float], held: Collection[int]) -> set[int]:
    """The stocks to hold after a decision: those ranked BUY_PCT or more, plus held stocks still ranked KEEP_PCT or more. A stock with no rank today is not held."""
    return {i for i, p in pct.items() if p >= BUY_PCT or (i in held and p >= KEEP_PCT)}


def run(scores: pd.DataFrame) -> pd.DataFrame:
    """The calls of every stock held, day by day, from the first day of `scores` (columns day, instrument_id, pct; an empty book then). A stock held on a non-decision day gets a HOLD row (with its rank if it
    was scored that day); a decision day gives BUY, HOLD or SELL rows. Stocks never held have no row."""
    out: list[tuple[date, int, str, float | None, bool, date | None]] = []
    by_day: dict[Any, pd.DataFrame] = {d: g for d, g in scores.groupby("day", sort=True)}
    days: list[date] = list(by_day)
    held: dict[int, date] = {}  # instrument -> the day it was bought
    for day, decide in zip(days, week_starts(days), strict=True):
        pct = {
            int(i): float(p)
            for i, p in zip(by_day[day]["instrument_id"], by_day[day]["pct"], strict=True)
        }
        if decide:
            keep = target_set(pct, set(held))
            for iid in sorted(set(held) - keep):
                out.append((day, iid, "SELL", pct.get(iid), False, None))
                del held[iid]
            kept = sorted(set(held))  # the held stocks that stay (before today's buys)
            for iid in sorted(keep - set(held)):
                held[iid] = day
                out.append((day, iid, "BUY", pct[iid], True, day))
            for iid in kept:
                out.append((day, iid, "HOLD", pct.get(iid), True, held[iid]))
        else:
            for iid in sorted(held):
                out.append((day, iid, "HOLD", pct.get(iid), True, held[iid]))
    return pd.DataFrame(out, columns=COLUMNS)


# --- data --------------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Points:
    """The stored rise odds the paper strategy needs for one decision day."""

    day: date
    scored: bool  # the day has scores at all (the nightly rise-odds run has been done)
    decision: bool  # the first session of its ISO week among the scored days
    pct: dict[int, float]


def load_scores(conn: psycopg.Connection) -> pd.DataFrame:
    rows = conn.execute(
        "SELECT day, instrument_id, pct::float8 FROM rise_odds WHERE kind='rel' AND horizon=5 ORDER BY day, instrument_id"
    ).fetchall()
    return pd.DataFrame(rows, columns=["day", "instrument_id", "pct"])


def load_points(conn: psycopg.Connection, day: date) -> Points:
    """The rise-odds ranks of `day` and whether it is a decision day (its ISO week differs from the previous scored day's, or there is none)."""
    rows = conn.execute(
        "SELECT instrument_id, pct::float8 FROM rise_odds WHERE kind='rel' AND horizon=5 AND day=%s",
        (day,),
    ).fetchall()
    prev = conn.execute(
        "SELECT max(day) FROM rise_odds WHERE kind='rel' AND horizon=5 AND day < %s", (day,)
    ).fetchone()
    before = None if prev is None else prev[0]
    return Points(
        day,
        bool(rows),
        before is None or before.isocalendar()[:2] != day.isocalendar()[:2],
        {int(i): float(p) for i, p in rows},
    )


def store(conn: psycopg.Connection, rows: pd.DataFrame) -> int:
    """Replace every stored row with `rows` (the rule is stateful across all stocks, so the whole history is remade each night)."""
    conn.execute("DELETE FROM rise_tilt_signal")
    nn = rows.astype(object).where(rows.notna(), None)  # NaN and None both become NULL
    data = [
        (r.day, r.instrument_id, r.action, r.pct, bool(r.in_position), r.entry_day, RULE_VERSION)
        for r in nn.itertuples()
    ]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO rise_tilt_signal (day, instrument_id, action, pct, in_position, entry_day, rule_version) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            data,
        )
    return len(data)


def nightly(conn: psycopg.Connection) -> Outcome:
    """Make the whole history again from the stored rise odds and store it. With no scores nothing is stored and the old rows stay."""
    scores = load_scores(conn)
    if scores.empty:
        return Outcome("no_bars", "there are no stored rise odds")
    rows = run(scores)
    n = store(conn, rows)
    return Outcome(
        "scored",
        f"{n} rows, {int((rows.action == 'BUY').sum())} buys, {int((rows.action == 'SELL').sum())} sells, to {scores['day'].max()}",
    )
