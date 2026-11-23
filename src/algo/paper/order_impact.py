# ruff: noqa: E501
"""What approving one order does to the account (owner asked 2026-11-23: put the decision support where the decision is made; 10 orders were rejected, 8 expired and none filled). Pure: the order, the stock's
risk profile, the cost and the account's marked holdings in, plain numbers and warnings out. Percentages are of the account's equity. Statistics, so floats. It never blocks or changes an order: facts and
limits crossed, nothing more. The limits are rules of thumb, fixed here and said in the warning."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

MAX_STOCK_PCT = 20.0  # one stock above this share of the account is a concentrated bet
MAX_INDUSTRY_PCT = 30.0
MAX_RISK_PCT = 2.0  # loss if the stop is hit, as a share of the account
HEAVY_COST_SHARE = 0.25  # round-trip cost as a share of one normal day's move (risk_card.cost_words calls this heavy)
MAX_ADV_SHARE_PCT = 5.0  # an order above this share of a day's traded value moves the price


def _pct(part: float, whole: float) -> float | None:
    return 100 * part / whole if whole > 0 else None


def impact(
    *,
    side: str,
    qty: Decimal,
    price: Decimal,
    profile: Mapping[str, float] | None,
    round_trip_pct: float | None,
    equity: Decimal,
    cash: Decimal,
    values: Mapping[str, Decimal],
    symbol: str,
    industry: str | None,
    industry_of: Mapping[str, str | None],
) -> dict[str, Any]:
    buy = side == "BUY"
    sign = 1.0 if buy else -1.0
    value, eq = float(qty * price), float(equity)
    held = float(values.get(symbol, 0))
    ind_before = sum(
        float(v)
        for s, v in values.items()
        if industry is not None and industry_of.get(s) == industry
    )
    stock_after = max(held + sign * value, 0.0)
    ind_after = max(ind_before + sign * value, 0.0) if industry is not None else None
    stop = profile["stop_distance"] if profile and buy else None
    risk = float(qty) * stop if stop is not None else None
    atr_pct = profile["atr_pct"] if profile else None
    share = round_trip_pct / atr_pct if round_trip_pct is not None and atr_pct else None
    adv = profile["adv_value"] if profile else None
    out: dict[str, Any] = {
        "value": value,
        "pct_of_equity": _pct(value, eq),
        "stop_price": float(price) - stop if stop is not None else None,
        "risk_if_stopped": risk,
        "risk_pct_of_equity": _pct(risk, eq) if risk is not None else None,
        "atr_pct": atr_pct,
        "round_trip_pct": round_trip_pct,
        "cost_vs_atr": share,
        "share_of_adv_pct": _pct(value, adv) if adv else None,
        "stock_pct_before": _pct(held, eq),
        "stock_pct_after": _pct(stock_after, eq),
        "industry": industry,
        "industry_pct_before": _pct(ind_before, eq) if industry is not None else None,
        "industry_pct_after": _pct(ind_after, eq) if ind_after is not None else None,
        "cash_pct_after": _pct(float(cash) - sign * value, eq),
        "warnings": [],
    }
    w: list[str] = out["warnings"]
    if buy:
        if (p := out["stock_pct_after"]) is not None and p > MAX_STOCK_PCT:
            w.append(f"{symbol} would be {p:.1f}% of the account (over {MAX_STOCK_PCT:.0f}%).")
        if (p := out["industry_pct_after"]) is not None and p > MAX_INDUSTRY_PCT:
            w.append(f"{industry} would be {p:.1f}% of the account (over {MAX_INDUSTRY_PCT:.0f}%).")
        if (p := out["risk_pct_of_equity"]) is not None and p > MAX_RISK_PCT:
            w.append(
                f"If the stop is hit you lose {p:.1f}% of the account (over {MAX_RISK_PCT:.0f}%)."
            )
        if float(cash) - value < 0:
            w.append("The order costs more than the cash left in the account.")
    if share is not None and share >= HEAVY_COST_SHARE:
        w.append(
            f"Getting in and out costs {round_trip_pct:.2f}%, which is {100 * share:.0f}% of a normal day's move."
        )
    if (p := out["share_of_adv_pct"]) is not None and p > MAX_ADV_SHARE_PCT:
        w.append(f"The order is {p:.0f}% of a normal day's traded value: it may move the price.")
    return out
