# ruff: noqa: E501
"""How the rise-odds calls did afterwards: for each past scored day, the model's top and bottom picks and what each did over the next 5 sessions, set against the median stock that day.
A call is a hit when a top pick beat (a bottom pick lagged) that median. Prices are the Kite adjusted daily bars, as the model's own. Days whose 5 sessions are not complete yet are left out.
Medians, not means: one bad bar in a pick would otherwise move a 15-stock average. Statistics, not money."""

from __future__ import annotations

from statistics import median
from typing import Any

import psycopg

from algo.market import rise_odds

_SQL = """
WITH d AS (SELECT DISTINCT day FROM rise_odds WHERE kind=%(k)s AND horizon=%(h)s ORDER BY day DESC LIMIT %(days)s),
px AS (
  SELECT instrument_id, ts::date AS dt, close, lead(close, %(h)s) OVER (PARTITION BY instrument_id ORDER BY ts) AS cx
  FROM bar_1d WHERE source='kite' AND ts::date >= (SELECT min(day) FROM d)
),
r AS (
  SELECT o.day, o.instrument_id, o.prob, px.cx / px.close - 1 AS ret
  FROM rise_odds o JOIN px ON px.instrument_id=o.instrument_id AND px.dt=o.day
  WHERE o.kind=%(k)s AND o.horizon=%(h)s AND o.day IN (SELECT day FROM d) AND px.cx IS NOT NULL AND px.close > 0
),
m AS (SELECT day, percentile_cont(0.5) WITHIN GROUP (ORDER BY ret) AS med, count(*) AS n FROM r GROUP BY day),
k AS (
  SELECT *, row_number() OVER (PARTITION BY day ORDER BY prob DESC, instrument_id) AS rt, row_number() OVER (PARTITION BY day ORDER BY prob, instrument_id) AS rb FROM r
)
SELECT k.day, CASE WHEN k.rt <= %(n)s THEN 'top' ELSE 'bottom' END, i.instrument_id, i.symbol, i.name, k.prob, 100 * k.ret, 100 * m.med, m.n
FROM k JOIN m USING (day) JOIN instrument i USING (instrument_id) WHERE k.rt <= %(n)s OR k.rb <= %(n)s ORDER BY k.day DESC, 2, k.prob DESC
"""


def summarise(rows: list[tuple[Any, ...]], picks: int) -> dict[str, Any]:
    """Rows are (day, side, instrument_id, symbol, name, prob, ret_pct, market_median_pct, n_stocks), as the query gives them."""
    days: dict[str, dict[str, Any]] = {}
    for day, side, iid, sym, name, prob, ret, med, n in rows:
        d = days.setdefault(
            day.isoformat(),
            {
                "day": day.isoformat(),
                "market_median_pct": round(float(med), 2),
                "stocks": int(n),
                "top": [],
                "bottom": [],
            },
        )
        d[side].append(
            {
                "instrument_id": iid,
                "symbol": sym,
                "name": name,
                "prob": round(float(prob), 4),
                "return_pct": round(float(ret), 2),
            }
        )
    out = []
    totals: dict[str, list[float]] = {"top": [], "bottom": []}
    hits: dict[str, list[bool]] = {"top": [], "bottom": []}
    for d in days.values():
        for side in ("top", "bottom"):
            rets = [p["return_pct"] for p in d[side]]
            d[f"{side}_median_pct"] = round(median(rets), 2) if rets else None
            d[f"{side}_hit_pct"] = (
                round(
                    100
                    * sum(
                        (r > d["market_median_pct"]) == (side == "top")
                        and r != d["market_median_pct"]
                        for r in rets
                    )
                    / len(rets),
                    1,
                )
                if rets
                else None
            )
            if rets:
                totals[side].append(median(rets) - d["market_median_pct"])
                hits[side] += [
                    (r > d["market_median_pct"]) == (side == "top") and r != d["market_median_pct"]
                    for r in rets
                ]
        out.append(d)
    summary = {
        side: {
            "days": len(totals[side]),
            "excess_pct": round(sum(totals[side]) / len(totals[side]), 2)
            if totals[side]
            else None,  # average over days of (the picks' median - the market median)
            "hit_pct": round(100 * sum(hits[side]) / len(hits[side]), 1) if hits[side] else None,
        }
        for side in ("top", "bottom")
    }
    return {"horizon": rise_odds.HORIZON, "picks": picks, "summary": summary, "days": out}


def history(
    conn: psycopg.Connection, *, kind: str, picks: int = 15, days: int = 40
) -> dict[str, Any]:
    rows = conn.execute(
        _SQL, {"k": kind, "h": rise_odds.HORIZON, "days": days, "n": picks}
    ).fetchall()
    return {"kind": kind, **summarise(rows, picks)}
