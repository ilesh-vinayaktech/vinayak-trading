# ruff: noqa: E501
"""The facts of one stock for an AI review, from the database: public market data only. The screener row is a wide table that also holds figures we do not share, so only fields named in TECHNICAL and
FUNDAMENTAL are copied. The result must pass `prompt.build`, which refuses any field outside the allowed list."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

import psycopg

from algo.ai_review.prompt import ALLOWED
from algo.data import sectors as sectors_data
from algo.live.market_calendar import IST
from algo.market import levels, stock_profile

BARS = 60
HORIZON = 5
HEADLINES = 8
HEADLINE_DAYS = 7
TECHNICAL = (
    "rsi_14",
    "macd_hist",
    "adx_14",
    "price_vs_sma50",
    "price_vs_sma200",
    "sma50_vs_sma200",
    "chg_1w",
    "chg_1m",
    "chg_3m",
    "chg_6m",
    "chg_1y",
    "pct_from_52w_high",
    "pct_from_52w_low",
    "volume_ratio",
    "delivery_pct",
    "delivery_vs_avg",
)
FUNDAMENTAL = (
    "pe",
    "pe_sector_median",
    "pb",
    "roe",
    "roa",
    "profit_growth_ttm",
    "revenue_growth_ttm",
    "net_margin",
    "dividend_yield",
    "market_cap",
    "promoter_pct",
    "promoter_change",
    "fii_pct",
    "fii_change",
    "dii_pct",
    "dii_change",
    "insider_buys_90d",
    "insider_net_90d",
    "gross_npa",
    "net_npa",
    "eps_growth",
)


class NoData(RuntimeError):
    """The stock has no daily bars (or none since its last split): there is nothing to review."""


def _pick(row: dict[str, Any], keys: tuple[str, ...]) -> dict[str, float]:
    out: dict[str, float] = {}
    for k in keys:
        v = row.get(k)
        try:
            if v is not None and not isinstance(v, bool):
                out[k] = round(float(v), 2)
        except (TypeError, ValueError):
            continue
    return out


def gather(conn: psycopg.Connection, instrument_id: int, now: datetime) -> dict[str, Any]:
    inst = conn.execute(
        "SELECT symbol, name FROM instrument WHERE instrument_id=%s", (instrument_id,)
    ).fetchone()
    if inst is None:
        raise NoData("no such stock")
    split = conn.execute(
        "SELECT max(ex_date) FROM corporate_action WHERE instrument_id=%s AND kind IN ('split','bonus') AND status='ok' AND ex_date <= %s",
        (instrument_id, now.astimezone(IST).date()),
    ).fetchone()
    rows = conn.execute(
        "SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8 FROM ("
        " SELECT DISTINCT ON (ts) * FROM bar_1d WHERE instrument_id=%s AND source='nse' ORDER BY ts, dataset_version DESC) x"
        " WHERE (ts AT TIME ZONE 'Asia/Kolkata')::date >= coalesce(%s::date, '1900-01-01') ORDER BY ts DESC LIMIT 400",
        (instrument_id, split[0] if split else None),
    ).fetchall()[::-1]
    if not rows:
        raise NoData(f"{inst[0]} has no daily bars to review")
    lv: dict[str, Any] | None = levels.analyse(
        [r[2] for r in rows], [r[3] for r in rows], [r[4] for r in rows], [r[5] for r in rows]
    )
    snap = conn.execute(
        "SELECT row FROM screener_snapshot WHERE instrument_id=%s", (instrument_id,)
    ).fetchone()
    row: dict[str, Any] = snap[0] if snap else {}
    out: dict[str, Any] = {
        "symbol": inst[0], "name": inst[1], "as_of": rows[-1][0].isoformat(), "horizon_days": HORIZON,
        "bars": [{"d": r[0].isoformat(), "o": round(r[1], 2), "h": round(r[2], 2), "l": round(r[3], 2), "c": round(r[4], 2), "v": int(r[5])} for r in rows[-BARS:]],
        "technical": _pick(row, TECHNICAL), "fundamentals": _pick(row, FUNDAMENTAL),
    }  # fmt: skip
    if lv is not None:
        out["levels"] = {
            "supports": [{"price": round(s["price"], 2), "touches": s["touches"]} for s in lv["supports"][:3]],
            "resistances": [{"price": round(s["price"], 2), "touches": s["touches"]} for s in lv["resistances"][:3]],
            "state": lv["status"]["state"], "high_52w": round(lv["high_52w"], 2), "low_52w": round(lv["low_52w"], 2),
        }  # fmt: skip
    prof = stock_profile.load(conn, instrument_id)
    if prof is not None and prof.profile is not None:
        out["risk"] = {
            "atr_pct": round(prof.profile["atr_pct"], 2),
            "max_drawdown_1y_pct": round(prof.profile["max_drawdown_pct"], 1),
            "median_traded_value_cr": round(prof.profile["adv_value"] / 1e7, 1),
        }
    signals: dict[str, float | str] = {}
    odds = conn.execute(
        "SELECT pct FROM rise_odds WHERE instrument_id=%s AND horizon=%s AND kind='rel' ORDER BY day DESC LIMIT 1",
        (instrument_id, HORIZON),
    ).fetchone()
    if odds:
        signals["rise_odds_rank_pct"] = round(
            float(odds[0]), 1
        )  # where the stock ranks among all stocks on our model's chance of beating the market over 5 sessions
    hold = conn.execute(
        "SELECT action, rank_pct FROM hold_signal WHERE instrument_id=%s ORDER BY day DESC LIMIT 1",
        (instrument_id,),
    ).fetchone()
    if hold:
        signals["hold_signal"], signals["hold_rank_pct"] = hold[0], round(float(hold[1]), 1)
    if signals:
        out["signals"] = signals
    sector = sectors_data.sectors_on(conn, now.astimezone(IST).date()).get(instrument_id)
    if sector:
        out["sector"] = sector
    news = conn.execute(
        "SELECT published_at, title FROM news_item WHERE %s = ANY(symbols) AND published_at >= %s ORDER BY published_at DESC LIMIT %s",
        (inst[0], now - timedelta(days=HEADLINE_DAYS), HEADLINES),
    ).fetchall()
    out["headlines"] = [
        {"d": p.astimezone(IST).date().isoformat(), "title": t[:160]} for p, t in news
    ]
    assert set(out) <= ALLOWED, (
        set(out) - ALLOWED
    )  # a field added here that the prompt does not allow fails loudly in tests, not silently in production
    return out


def fingerprint(f: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(f, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
