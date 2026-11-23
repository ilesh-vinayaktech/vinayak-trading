# ruff: noqa: E501
"""What the paper book looks like as ONE portfolio (owner asked 2026-11-23 for more decision support): how concentrated it is, which sectors it leans on, how alike its
holdings move, how volatile it is and how much it moves with the market. Pure: marked values and daily returns in, numbers out; statistics, so floats. Weights are shares
of total equity (cash included), so cash lowers volatility and beta. Return statistics need MIN_DAYS days on which the market and every counted holding all have a return.
ponytail: the portfolio return is the weighted sum of daily returns (weights held fixed, no drift between days), good enough for a risk read, not for performance."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import numpy as np

MIN_DAYS = 60
TRADING_DAYS = 250
UNCLASSIFIED = "Unclassified"


def analyse(
    values: Mapping[str, float],
    cash: float,
    returns: Mapping[str, Mapping[date, float]],
    market: Mapping[date, float],
    sector_of: Mapping[str, str | None],
) -> dict[str, Any]:
    total = cash + sum(values.values())
    w = {s: v / total for s, v in values.items()} if total > 0 else {}
    top = max(w, key=lambda s: w[s]) if w else None
    stock_total = sum(values.values())
    hhi = sum((v / stock_total) ** 2 for v in values.values()) if stock_total > 0 else None
    by_sector: dict[str, float] = {}
    for s, x in w.items():
        k = sector_of.get(s) or UNCLASSIFIED
        by_sector[k] = by_sector.get(k, 0.0) + x
    out: dict[str, Any] = {
        "cash_pct": 100 * cash / total if total > 0 else None,
        "top": None if top is None else {"symbol": top, "pct": 100 * w[top]},
        "effective_names": None if not hhi else 1 / hhi,
        "sectors": [
            {"sector": k, "pct": 100 * v}
            for k, v in sorted(by_sector.items(), key=lambda kv: -kv[1])
        ],
        "missing_history": sorted(s for s in values if s not in returns),
        "volatility_pct": None,
        "beta": None,
        "avg_correlation": None,
        "days": 0,
    }
    held = [s for s in values if s in returns]
    if not held or not market:
        return out
    common = sorted(set(market).intersection(*(set(returns[s]) for s in held)))
    out["days"] = len(common)
    if len(common) < MIN_DAYS:
        return out
    r = np.array([[returns[s][d] for d in common] for s in held])
    m = np.array([market[d] for d in common])
    wv = np.array([w[s] for s in held])
    port = wv @ r  # cash earns zero, so it is simply absent from the sum
    out["volatility_pct"] = float(100 * port.std(ddof=1) * np.sqrt(TRADING_DAYS))
    out["beta"] = float(np.cov(port, m)[0, 1] / m.var(ddof=1))
    if len(held) > 1:
        c = np.corrcoef(r)
        out["avg_correlation"] = float(c[np.triu_indices(len(held), 1)].mean())
    return out


def max_drawdown(equity: Sequence[float]) -> float | None:
    """Worst peak-to-trough fall of a value series, in % (<= 0)."""
    if not equity:
        return None
    peak, worst = equity[0], 0.0
    for e in equity:
        peak = max(peak, e)
        worst = min(worst, e / peak - 1)
    return 100 * worst
