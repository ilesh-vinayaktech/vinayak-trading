# ruff: noqa: E501
"""What an industry looks like on value, quality, growth and money flow (owner asked 2026-11-23 for more decision support): the median of each figure over the stocks in
the group that HAVE it, from today's screener row. A median needs MIN_N stocks; with fewer there is none (one odd stock must not speak for an industry). Pure; statistics, so floats.
These are today's figures, not a signal: our studies found no edge in fundamentals ranks, so the panel presents them as context."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from statistics import median
from typing import Any

MIN_N = 5
MEASURES = (
    "pe",
    "roe",
    "profit_growth_ttm",
    "revenue_growth_ttm",
    "delivery_vs_avg",
    "fii_change",
    "dii_change",
    "promoter_change",
)


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in MEASURES:
        vals = [x for x in (_num(r.get(k)) for r in rows) if x is not None]
        out[k] = {"median": median(vals) if len(vals) >= MIN_N else None, "n": len(vals)}
    buys = [x for x in (_num(r.get("insider_buys_90d")) for r in rows) if x is not None]
    out["insider_buying"] = {
        "stocks": sum(1 for b in buys if b > 0),
        "buys": int(sum(b for b in buys if b > 0)),
    }
    return out
