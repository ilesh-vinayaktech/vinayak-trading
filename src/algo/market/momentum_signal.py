# ruff: noqa: E501
"""The momentum x delivery signal: a BUY / HOLD / SELL call per liquid stock from the rule frozen on 2026-11-21 (research: scripts/study_mom_delivery.py).

The rule. On the last session of each month the liquid stocks (20-session traded value of Rs 5 crore or more) are scored by RANK(12-1 month return) + RANK(60-session delivery %), each ranked among the liquid stocks that day;
a stock in the worst 20% of delivery rank is not scored. The best 40 scores not under their own 100-session average are candidates; free slots (20 in all) are filled from them in score order, bought at the next open.
A held stock is sold at the next open after its first close under its 100-session average. Nothing else sells it. Long only, equal size, monthly entries, no stop.

Evidence, stated plainly. Development data 2019-11..2024-12: CAGR +45.9%, Sharpe 2.15, max drawdown -24% against plain momentum +47.0% / 1.97 / -39%. The 2025-01..2026-11 holdout, read ONCE on the owner's
instruction outside the holdout policy's batch route (non-confirmatory): CAGR +5.7%, Sharpe 0.49, max drawdown -16% against plain momentum +24.7% / 1.20 / -25% and the equal-weight basket -0.4%; it beat only 35% of random
picks from its own universe. So the development edge did NOT replicate: this is shown as a chart of the rule, not as a validated strategy. Differences from the study: the stocks are the ones listed now (delisted names are not in
the book, so the history is not the study's exact trades), and the corporate-action windows the study skipped are not masked. Prices are Kite's adjusted daily bars; delivery % is NSE's, rescaled to Kite's volume.
Nothing here reads the system clock."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import psycopg

from algo.market.rise_odds import Outcome

RULE_VERSION = "momdel1"
SLOTS = 20
TOP_CANDIDATES = (
    2 * SLOTS
)  # the best 40 by score are candidates; the free slots are filled from them in score order
DELIVERY_FLOOR = 0.2  # the worst 20% of delivery rank is not scored
DELIVERY_WINDOW = 60
DMA = 100
MOM_LOOKBACK, MOM_SKIP = (
    252,
    21,
)  # the 12-1 month return: close 21 sessions ago over close 252 sessions ago
MIN_TURNOVER_CR = 5.0
START = date(
    2019, 11, 1
)  # the study's first signal day: an empty book then (earlier days only feed the lookbacks)
HISTORY_FROM = date(2018, 6, 1)
GONE_AFTER = 20  # a held stock with no bar for this many sessions in a row leaves its slot (halted for good or delisted)
COLUMNS = ["day", "instrument_id", "action", "score", "rank_pct", "in_position", "entry_day"]

Frame = pd.DataFrame


def prepare(close: Frame, volume: Frame, delivery: Frame) -> tuple[Frame, Frame, Frame]:
    """(score, rank_pct, below): the composite score of each liquid stock each day (NaN when not scored), its percentile among the day's scored stocks (0-100), and whether the close is under its 100-session average."""
    liquid = (
        (close * volume).rolling(20, min_periods=15).mean() / 1e7 >= MIN_TURNOVER_CR
    ) & close.notna()
    mom = (close.shift(MOM_SKIP) / close.shift(MOM_LOOKBACK) - 1).where(liquid)
    dp = (
        delivery.rolling(DELIVERY_WINDOW, min_periods=40).sum()
        / volume.rolling(DELIVERY_WINDOW, min_periods=40).sum()
    ).where(liquid)
    rd, rm = dp.rank(axis=1, pct=True), mom.rank(axis=1, pct=True)
    score = (rm + rd).where(rd > DELIVERY_FLOOR)
    below = close < close.rolling(DMA, min_periods=80).mean()
    return score, score.rank(axis=1, pct=True) * 100, below


def run(close: Frame, volume: Frame, delivery: Frame, start: date = START) -> Frame:
    """The BUY / HOLD / SELL rows of every stock held, day by day from `start` (an empty book then). A call is made after the day's close and filled at the next open. Flat stocks have no row."""
    score, rank_pct, below = prepare(close, volume, delivery)
    days = pd.DatetimeIndex(close.index)
    last = days[-1]
    month_end = np.append(
        days[1:].month != days[:-1].month, (last + pd.offsets.BDay(1)).month != last.month
    )
    S, R, B, C = score.to_numpy(), rank_pct.to_numpy(), below.to_numpy(), close.to_numpy()
    ids = close.columns.to_numpy()
    held: dict[int, int] = {}  # column -> row of the day it was bought
    out: list[tuple[date, int, str, float | None, float | None, bool, date | None]] = []
    for i, day in enumerate(days):
        if day.date() < start:
            continue
        for j in list(held):
            if np.isnan(C[max(0, i - GONE_AFTER) : i + 1, j]).all():
                del held[j]  # no bars for a month: the slot is released without a call
        for j in sorted(held):
            if i > held[j] and B[i, j]:
                out.append((day.date(), int(ids[j]), "SELL", None, None, False, None))
                del held[j]
            else:
                out.append(
                    (day.date(), int(ids[j]), "HOLD", None, None, True, days[held[j]].date())
                )
        if month_end[i]:
            ok = np.nonzero(np.isfinite(S[i]) & ~B[i])[0]
            for j in ok[np.argsort(-S[i, ok], kind="stable")[:TOP_CANDIDATES]]:
                if len(held) >= SLOTS:
                    break
                if int(j) not in held:
                    held[int(j)] = i
                    out.append(
                        (
                            day.date(),
                            int(ids[j]),
                            "BUY",
                            float(S[i, j]),
                            float(R[i, j]),
                            True,
                            day.date(),
                        )
                    )
    return pd.DataFrame(out, columns=COLUMNS)


# --- data --------------------------------------------------------------------------------------------------------------------------

# Kite's adjustment of a few schemes of arrangement is wrong: an instrument's history before its last unexplained one-day jump (more than 4x or under 0.25x) is dropped (as in algo.market.hold_signal).
_GUARD = (
    "LEFT JOIN (SELECT instrument_id, max(ts) AS jts FROM (SELECT instrument_id, ts, close / NULLIF(lag(close) OVER (PARTITION BY instrument_id ORDER BY ts), 0) AS r FROM bar_1d WHERE source='kite') t"
    " WHERE r > 4 OR r < 0.25 GROUP BY instrument_id) lj ON lj.instrument_id = k.instrument_id"
)


def load_panel(conn: psycopg.Connection, last: date) -> tuple[Frame, Frame, Frame]:
    """(close, volume, delivery qty) frames, a row per session and a column per stock: Kite adjusted bars, delivery from the NSE bhavcopy rescaled to Kite's volume."""
    rows = conn.execute(
        "SELECT DISTINCT ON (k.instrument_id, k.ts) k.instrument_id, (k.ts AT TIME ZONE 'Asia/Kolkata')::date, k.close::float8, k.volume::float8,"
        " (n.delivery_qty * k.volume / NULLIF(n.volume, 0))::float8 FROM bar_1d k "
        "LEFT JOIN bar_1d n ON n.instrument_id = k.instrument_id AND n.ts = k.ts AND n.source = 'nse' AND n.series = 'EQ' "
        + _GUARD
        + " WHERE k.source='kite' AND (lj.jts IS NULL OR k.ts >= lj.jts) AND k.ts >= %s::date AND k.ts < %s::date + 1"
        " AND k.instrument_id IN (SELECT DISTINCT instrument_id FROM bar_1d WHERE source='nse' AND series='EQ')"
        " ORDER BY k.instrument_id, k.ts, k.dataset_version DESC",
        (HISTORY_FROM, last),
    ).fetchall()
    d = pd.DataFrame(rows, columns=["iid", "d", "c", "v", "dq"])
    d["d"] = pd.to_datetime(d["d"])
    return tuple(d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("c", "v", "dq"))  # type: ignore[return-value]


def latest_bar_day(conn: psycopg.Connection) -> date | None:
    row = conn.execute(
        "SELECT max((ts AT TIME ZONE 'Asia/Kolkata')::date) FROM bar_1d WHERE source='kite'"
    ).fetchone()
    return None if row is None else row[0]


def store(conn: psycopg.Connection, rows: Frame) -> int:
    """Replace every stored row with `rows` (the rule is stateful across all stocks, so the whole history is remade each night)."""
    conn.execute("DELETE FROM momentum_signal")
    nn = rows.astype(object).where(rows.notna(), None)  # NaN and None both become NULL
    data = [
        (
            r.day,
            r.instrument_id,
            r.action,
            r.score,
            r.rank_pct,
            bool(r.in_position),
            r.entry_day,
            RULE_VERSION,
        )
        for r in nn.itertuples()
    ]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO momentum_signal (day, instrument_id, action, score, rank_pct, in_position, entry_day, rule_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            data,
        )
    return len(data)


def nightly(conn: psycopg.Connection) -> Outcome:
    """Make the whole history again from the bars and store it. Not scored (no_bars, too_little_history) leaves the stored rows alone."""
    last = latest_bar_day(conn)
    if last is None:
        return Outcome("no_bars", "no Kite daily bars")
    close, volume, delivery = load_panel(conn, last)
    if len(close) < MOM_LOOKBACK + 40:
        return Outcome(
            "too_little_history", f"{len(close)} sessions of bars, need {MOM_LOOKBACK + 40}"
        )
    rows = run(close, volume, delivery)
    n = store(conn, rows)
    return Outcome(
        "scored",
        f"{n} rows, {int((rows.action == 'BUY').sum())} buys, {int((rows.action == 'SELL').sum())} sells, to {last}",
    )
