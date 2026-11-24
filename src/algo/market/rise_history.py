# ruff: noqa: E501
"""What the rise-odds picks of one past day did since: day D's top and bottom picks, and their change from D's close at the close of each following session (up to 5), set against the median stock.
Sessions not yet traded are None, so a call made 2 sessions ago shows 2 columns. Prices are the Kite adjusted daily bars, as the model's own. Statistics, not money."""

from __future__ import annotations

from collections import Counter
from datetime import date
from statistics import median
from typing import Any

import psycopg

from algo.market import rise_odds

STEPS = rise_odds.HORIZON

_DAYS = "SELECT DISTINCT day FROM rise_odds WHERE kind=%s AND horizon=%s ORDER BY day DESC LIMIT %s"
_SQL = f"""
WITH dd AS (
  SELECT DISTINCT ON (instrument_id, ts::date) instrument_id, ts::date AS dt, close FROM bar_1d
  WHERE source='kite' AND ts::date >= %(day)s AND ts::date < %(day)s + 21 ORDER BY instrument_id, ts::date, ts DESC, dataset_version DESC
),
sess AS (SELECT dt, row_number() OVER (ORDER BY dt) AS rn FROM (SELECT DISTINCT dt FROM dd) s),
px AS (SELECT dd.instrument_id, dd.dt, dd.close, sess.rn FROM dd JOIN sess USING (dt))
SELECT i.instrument_id, i.symbol, i.name, o.prob, i.delisted_on IS NOT NULL,
  {", ".join(f"max(px.close) FILTER (WHERE px.rn={k + 1}), max(px.dt) FILTER (WHERE px.rn={k + 1})" for k in range(STEPS + 1))}
FROM rise_odds o JOIN instrument i USING (instrument_id) JOIN px USING (instrument_id)
WHERE o.kind=%(k)s AND o.horizon=%(h)s AND o.day=%(day)s
GROUP BY i.instrument_id, i.symbol, i.name, o.prob, i.delisted_on
HAVING max(px.dt) FILTER (WHERE px.rn=1) = %(day)s AND max(px.close) FILTER (WHERE px.rn=1) > 0
"""  # noqa: S608 (the pivot columns are built from a constant)


def _strip(s: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in s.items() if k != "gone"}


def path(rows: list[tuple[Any, ...]], picks: int) -> dict[str, Any]:
    """Rows are (instrument_id, symbol, name, prob, delisted, c0, d0, c1, d1, ... c5, d5) as the query gives them."""
    stocks = []
    for iid, sym, name, prob, gone, *cd in rows:
        c = [cd[2 * k] for k in range(STEPS + 1)]
        rets = [
            None if c[k] is None else round(100 * (float(c[k]) / float(c[0]) - 1), 2)
            for k in range(1, STEPS + 1)
        ]
        stocks.append(
            {
                "instrument_id": iid,
                "symbol": sym,
                "name": name,
                "prob": round(float(prob), 4),
                "gone": gone,
                "price": round(float(c[0]), 2),
                "prices": [None if x is None else round(float(x), 2) for x in c[1:]],
                "returns": rets,
            }
        )
    dates = [
        Counter(r[6 + 2 * k] for r in rows if r[6 + 2 * k] is not None).most_common(1)
        for k in range(1, STEPS + 1)
    ]
    days = [d[0][0].isoformat() if d else None for d in dates]
    mkt = [
        round(median(s["returns"][k] for s in stocks if s["returns"][k] is not None), 2)
        if any(s["returns"][k] is not None for s in stocks)
        else None
        for k in range(STEPS)
    ]
    live = sorted((s for s in stocks if not s["gone"]), key=lambda s: (-s["prob"], s["symbol"]))
    return {
        "horizon": STEPS,
        "sessions": days,
        "market_median_pct": mkt,
        "stocks": len(stocks),
        "top": [_strip(s) for s in live[:picks]],
        "bottom": [_strip(s) for s in live[::-1][:picks]],
    }


def history(
    conn: psycopg.Connection, *, kind: str, day: date | None = None, picks: int = 15, days: int = 40
) -> dict[str, Any]:
    scored = [r[0] for r in conn.execute(_DAYS, (kind, STEPS, days)).fetchall()]
    chosen = day if day in scored else (scored[0] if scored else None)
    out: dict[str, Any] = {
        "kind": kind,
        "scored_days": [d.isoformat() for d in scored],
        "day": chosen.isoformat() if chosen else None,
    }
    if chosen is None:
        return {
            **out,
            "horizon": STEPS,
            "sessions": [],
            "market_median_pct": [],
            "stocks": 0,
            "top": [],
            "bottom": [],
        }
    rows = conn.execute(_SQL, {"k": kind, "h": STEPS, "day": chosen}).fetchall()
    return {**out, **path(rows, picks)}
