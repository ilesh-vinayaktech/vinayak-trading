# ruff: noqa: E501
"""The market zone for the dashboard (TODO 6.3): how fearful or greedy the market is today, what kind of market it is, the breadth behind that and a year of history.
Read-only, from `market_regime_daily` (built nightly by scripts/build_market_zone.py). Anyone who can read research can read it."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Any, cast
from uuid import UUID

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from algo.api import queries
from algo.api.security import CurrentUser, PortalSettings, WConn
from algo.data import global_markets, news_laya
from algo.data import index_members as index_members_data
from algo.data import sectors as sectors_data
from algo.live.index_store import read_quotes
from algo.live.market_calendar import IST
from algo.market import (
    base_patterns,
    context,
    forecast,
    hold_signal,
    index_chart,
    industry_stats,
    industry_trend,
    levels,
    live_zone,
    momentum_signal,
    notes,
    performance,
    predict,
    range_forecast,
    rank_signal,
    rise_effect,
    rise_history,
    rise_odds,
    rise_tilt,
    risk_card,
    sectors,
    stock_notes,
    stock_profile,
    volatility,
)
from algo.portal import price_alerts, watchlist

router = APIRouter(prefix="/api/market", tags=["market"])
HISTORY_DAYS = 10_000  # every stored day; the page picks 1 year, 3 years or all
NAMES = {
    "momentum": "Index trend against its 125-day average",
    "breadth": "Stocks above their 50-day average",
    "highs_lows": "New 52-week highs against lows",
    "volatility": "India VIX (calm is greed)",
    "advance_decline": "Advancers against decliners",
    "stocks_vs_bonds": "Stocks against government bonds",
    "risk_appetite": "High-beta against low-volatility stocks",
    "size_appetite": "Small caps against large caps",
    "gold_demand": "Gold against stocks (gold winning is fear)",
    "fii_positioning": "FII net position in index futures",
}


def _st(request: Request) -> PortalSettings:
    st: PortalSettings = request.app.state.portal
    return st


def _num(v: Any) -> float | None:
    return None if v is None else float(v)


LIVE_TTL = timedelta(
    seconds=30
)  # the live reading is worked out at most this often, however many people have the page open
_live_lock = threading.Lock()
_notes_lock = threading.Lock()


def _live(
    request: Request, conn: Any, now: datetime, today: date
) -> tuple[live_zone.LiveZone | None, datetime | None]:
    """Today's zone from live prices and when it was worked out, or (None, None) (the snapshot stays). Cached on the app for LIVE_TTL; a failure never breaks the page."""
    with _live_lock:
        cache: dict[str, Any] = request.app.state.__dict__.setdefault(
            "live_zone_cache", {"at": None, "day": None, "value": None}
        )
        at = cache["at"]
        if at is not None and cache["day"] == today and now - at < LIVE_TTL:
            return cache["value"], at
        try:
            value = live_zone.live_zone(conn, today, HISTORY_DAYS)
        except Exception:  # a broken live reading must not take the zone page down; the nightly snapshot is still right
            logging.getLogger(__name__).exception("live market zone failed")
            value = None
        cache.update(at=now, day=today, value=value)
        return value, now


@router.get("/zone")
def zone(request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    cols = "day, universe, advancers, decliners, unchanged, n50, above50, n200, above200, highs, lows, fear_greed, label, trend, volatility, components"
    row = conn.execute(
        f"SELECT {cols} FROM market_regime_daily ORDER BY day DESC LIMIT 1"
    ).fetchone()
    now = _st(request).clock.now()
    today = now.astimezone(IST).date()
    live, worked_out = _live(request, conn, now, today)
    if row is None and live is None:
        return {"latest": None, "history": [], "drivers": []}
    if live is not None:  # today's reading from live prices, scored against the same history
        b = live.breadth
        comps = live.components
        latest: dict[str, Any] = {
            "day": today.isoformat(), "age_days": 0, "live": True, "as_of": None if worked_out is None else worked_out.isoformat(),
            "fear_greed": None if live.fear_greed is None else round(live.fear_greed, 2), "label": live.label, "trend": live.trend, "volatility": live.volatility,
            "universe": b.universe, "advancers": b.advancers, "decliners": b.decliners, "unchanged": b.unchanged,
            "pct_above_50": None if b.pct_above_50 is None else round(b.pct_above_50, 1),
            "pct_above_200": None if b.pct_above_200 is None else round(b.pct_above_200, 1),
            "highs": b.highs, "lows": b.lows,
        }  # fmt: skip
        history = [{"day": d.isoformat(), "fear_greed": f, "trend": t} for d, f, t in live.history]
    else:
        assert row is not None
        (
            day,
            universe,
            adv,
            dec,
            unch,
            n50,
            a50,
            n200,
            a200,
            highs,
            lows,
            fg,
            label,
            trend,
            vol,
            comps,
        ) = row
        latest = {
            "day": day.isoformat(), "age_days": (today - day).days, "live": False, "as_of": None,
            "fear_greed": _num(fg), "label": label, "trend": trend, "volatility": vol, "universe": universe,
            "advancers": adv, "decliners": dec, "unchanged": unch,
            "pct_above_50": None if not n50 else round(100.0 * a50 / n50, 1),
            "pct_above_200": None if not n200 else round(100.0 * a200 / n200, 1),
            "highs": highs, "lows": lows,
        }  # fmt: skip
        stored = conn.execute(
            "SELECT day, fear_greed, trend FROM market_regime_daily WHERE fear_greed IS NOT NULL ORDER BY day DESC LIMIT %s", (HISTORY_DAYS,)
        ).fetchall()  # fmt: skip
        history = [
            {"day": d.isoformat(), "fear_greed": _num(f), "trend": t}
            for d, f, t in reversed(stored)
        ]
    reading = {} if live is None else live.readings
    ranked = sorted(
        ((k, float(v)) for k, v in (comps or {}).items() if v is not None), key=lambda kv: kv[1]
    )
    return {
        "latest": latest,
        "drivers": [
            {"key": k, "name": NAMES[k], "score": round(v, 1), "reading": reading.get(k)}
            for k, v in reversed(ranked)
        ],
        "history": history,
    }


@router.get("/zone/performance")
def zone_performance(who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Nifty 50 against the zone history: its close for each day of the history window, and its average return after each zone over all stored days."""
    scored = [
        (d, float(f))
        for d, f in conn.execute(
            "SELECT day, fear_greed FROM market_regime_daily WHERE fear_greed IS NOT NULL ORDER BY day"
        ).fetchall()
    ]
    closes = [
        (d, float(c))
        for d, c in conn.execute(
            "SELECT trade_date, close FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 50' ORDER BY trade_date"
        ).fetchall()
    ]
    window = {d for d, _ in scored[-HISTORY_DAYS:]}
    return {
        "nifty": [{"day": d.isoformat(), "close": c} for d, c in closes if d in window],
        "zones": performance.by_zone(scored, closes),
    }


@router.get("/sectors")
def sector_rotation(request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Where money is flowing: each sector index's returns, strength against the Nifty 500 and rotation quadrant, strongest first."""
    dates, bench, series = sectors.load(conn)
    rows = sorted(sectors.rotation(series, bench), key=lambda r: -r.score)
    symbol_of = {name: sym for sym, name in sectors.SECTORS.items()}
    today = datetime.combine(_st(request).clock.now().astimezone(IST).date(), time(0), IST)
    quotes = read_quotes(
        conn, list(sectors.SECTORS), today
    )  # the sector index's live level and change from yesterday's close, while the feed runs

    def now_of(name: str) -> dict[str, Any] | None:
        q = quotes.get(symbol_of.get(name, ""))
        if q is None or not q[1]:
            return None
        return {
            "ltp": round(q[0], 2),
            "prev_close": round(q[1], 2),
            "change_pct": 100.0 * (q[0] - q[1]) / q[1],
            "as_of": q[2].isoformat(),
        }

    return {
        "as_of": dates[-1].isoformat() if dates and rows else None,
        "benchmark": sectors.BENCHMARK,
        "sectors": [
            {
                "name": r.name, "symbol": symbol_of.get(r.name), "now": now_of(r.name), "score": round(r.score, 1), "close": round(r.close, 2), "ret_1d": r.ret_1d, "ret_5d": r.ret_5d,
                "ret_21d": r.ret_21d, "ret_63d": r.ret_63d, "ret_252d": r.ret_252d, "above_50": r.above_50, "above_200": r.above_200,
                "rs_ratio": round(r.rs_ratio, 2), "rs_momentum": round(r.rs_momentum, 2), "quadrant": r.quadrant,
            }
            for r in rows
        ],
    }  # fmt: skip


def _skill(s: Any) -> dict[str, Any] | None:
    if s is None:
        return None
    return {
        "n": s.n, "hit_rate": s.hit_rate, "base_rate": s.base_rate, "base_hit": s.base_hit, "brier_skill": s.brier_skill,
        "beats_guessing": s.brier_skill > 0.005 and s.hit_rate > s.base_hit,
        "calibration": [{"predicted": a, "actual": b, "n": n} for a, b, n in s.calibration],
    }  # fmt: skip


def _live_moves(request: Request, conn: Any) -> dict[str, Any]:
    """What the market and each sector are doing today, from the live index quotes (empty while the feed is off): the change from yesterday's close, in %."""
    today = datetime.combine(_st(request).clock.now().astimezone(IST).date(), time(0), IST)
    quotes = read_quotes(conn, ["NIFTY 500", *sectors.SECTORS], today)

    def change(symbol: str) -> float | None:
        q = quotes.get(symbol)
        return None if q is None or not q[1] else 100.0 * (q[0] - q[1]) / q[1]

    as_of = quotes.get("NIFTY 500")
    return {
        "market_change_pct": change("NIFTY 500"),
        "as_of": None if as_of is None else as_of[2].isoformat(),
        "sectors": {
            name: c for sym, name in sectors.SECTORS.items() if (c := change(sym)) is not None
        },
    }


def _overnight(conn: Any, as_of: date) -> dict[str, Any]:
    """What the world did overnight before the session the forecast is for (the next weekday after `as_of`): the US sessions, and what GIFT Nifty indicated at 08:45."""
    target = as_of + timedelta(days=1)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    us = {
        k: global_markets.last_session_return(global_markets.series(conn, s), target)
        for k, s in (("sp", "SP500"), ("nq", "NASDAQ"), ("vix", "VIXUS"))
    }
    gift = dict(global_markets.series(conn, global_markets.GIFT))
    close = conn.execute(
        "SELECT close FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 50' AND trade_date=%s",
        (as_of,),
    ).fetchone()
    gap = 100.0 * (gift[target] / float(close[0]) - 1) if target in gift and close else None
    closes = {
        d: float(c)
        for d, c in conn.execute(
            "SELECT trade_date, close FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 500' ORDER BY trade_date"
        )
    }
    n50 = {
        d: float(c)
        for d, c in conn.execute(
            "SELECT trade_date, close FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 50' ORDER BY trade_date"
        )
    }
    days = sorted(closes)
    pairs = [
        (100.0 * (g / n50[prev] - 1), 100.0 * (closes[d] / closes[prev] - 1))
        for prev, d in zip(days, days[1:], strict=False)
        if (g := gift.get(d)) is not None and prev in n50
    ]
    return {
        "for_day": target.isoformat(),
        **us,
        "gift_gap_pct": gap,
        "gift_history": performance.gift_buckets(pairs),
    }


@router.get("/index/bars")
def index_chart_bars(
    symbol: str,
    who: CurrentUser,
    conn: WConn,
    timeframe: str = "1d",
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """Candles of one index for the index page's chart, in the stock charts' shape: daily, weekly and monthly from the Kite daily candles, intraday from the stored one-minute bars."""
    try:
        got = index_chart.index_bars(conn, symbol, timeframe, start, end)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if got is None:
        raise HTTPException(404, f"no candles for the index {symbol}")
    return got


@router.get("/range-forecast")
def range_forecast_view(who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """The expected Nifty 500 high-low range for the day (research forecast range-ridge-v1, forward validation in progress, docs/forecast/volatility_v1_spec.md): the latest forecast,
    the 5-session average and yesterday's range beside it, the last resolved forecasts against what happened, and how many have resolved of the 500 the one-time evaluation needs."""
    latest = conn.execute(
        "SELECT as_of, made_at, forecast_range, target_day, actual_range FROM range_forecast_log WHERE model_version=%s ORDER BY as_of DESC LIMIT 1",
        (range_forecast.VERSION,),
    ).fetchone()
    resolved = conn.execute(
        "SELECT count(*) FROM range_forecast_log WHERE model_version=%s AND actual_range IS NOT NULL",
        (range_forecast.VERSION,),
    ).fetchone()
    record = [
        {"target_day": d.isoformat(), "forecast": float(f), "actual": float(a)}
        for d, f, a in conn.execute(
            "SELECT target_day, forecast_range, actual_range FROM range_forecast_log WHERE model_version=%s AND actual_range IS NOT NULL ORDER BY as_of DESC LIMIT 8",
            (range_forecast.VERSION,),
        )
    ]
    out: dict[str, Any] = {
        "latest": None,
        "five_session_avg": None,
        "yesterday_range": None,
        "record": record,
        "resolved": int(resolved[0]) if resolved else 0,
        "needed": 500,
    }
    if latest is None:
        return out
    as_of, made_at, fr, target, actual = latest
    sess = range_forecast._sessions(conn, as_of)[-5:]
    nxt = target or as_of + timedelta(days=1)
    while target is None and nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    out["latest"] = {
        "as_of": as_of.isoformat(),
        "for_day": nxt.isoformat(),
        "made_at": made_at.isoformat(),
        "forecast_range": float(fr),
        "actual_range": None if actual is None else float(actual),
        "version": range_forecast.VERSION,
    }
    if len(sess) == 5:
        ranges = [volatility.range_pct(s) for s in sess]
        out["five_session_avg"], out["yesterday_range"] = sum(ranges) / 5, ranges[-1]
    return out


@router.get("/forecast")
def forecast_view(request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Tomorrow and next week for the market and each sector: the probability of UP with the evidence behind it, how this model has done against plain guessing
    (walk-forward history, and live once it has outcomes) and its biggest recent misses. Built nightly by scripts/build_predictions.py."""
    versions = [forecast.version(q) for q in forecast.PRODUCTS]
    latest = conn.execute(
        "SELECT max(as_of) FROM prediction_log WHERE live AND model_version = ANY(%s)", (versions,)
    ).fetchone()
    day = latest[0] if latest else None
    if day is None:
        return {
            "as_of": None,
            "market": [],
            "sectors": [],
            "record": [],
            "misses": [],
            "today": None,
            "overnight": None,
        }
    rows = conn.execute(
        "SELECT subject, horizon_days, p_up, evidence, model_version FROM prediction_log WHERE live AND as_of=%s AND model_version = ANY(%s) ORDER BY subject, horizon_days",
        (day, versions),
    ).fetchall()
    morning = forecast.version("morning")
    product = (
        "morning" if any(r[4] == morning for r in rows if r[0] == "MARKET") else "night"
    )  # the morning forecast replaces the night's on the page once it exists
    by: dict[str, dict[int, tuple[float, list[Any]]]] = {}
    for subject, h, p, ev, _v in sorted(
        rows, key=lambda r: r[4] == morning
    ):  # the morning rows come last and win
        by.setdefault(subject, {})[h] = (float(p), ev)
    market = [
        {"horizon_days": h, "p_up": p, "evidence": ev}
        for h, (p, ev) in sorted(by.get("MARKET", {}).items())
    ]
    sect = sorted(
        (
            {"name": s, "p_1d": v.get(1, (None, []))[0], "p_5d": v.get(5, (None, []))[0], "evidence": v.get(1, (None, []))[1][:2]}
            for s, v in by.items() if s != "MARKET"
        ),
        key=lambda r: -(r["p_1d"] if isinstance(r["p_1d"], float) else 0.0),
    )  # fmt: skip
    record = []
    for q in forecast.PRODUCTS:
        for h in forecast.HORIZONS:
            for live in (False, True):
                s = _skill(forecast.track_record(conn, "MARKET", h, live, product=q))
                if s:
                    record.append(
                        {"subject": "Market", "product": q, "horizon_days": h, "live": live, **s}
                    )
    misses = [
        {"as_of": d.isoformat(), "p_up": float(p), "realized": float(r), "went_up": bool(u), "evidence": ev}
        for d, p, r, u, ev in conn.execute(
            "SELECT as_of, p_up, realized, outcome_up, evidence FROM prediction_log WHERE subject='MARKET' AND horizon_days=1 AND outcome_up IS NOT NULL"
            " AND model_version=%s AND ((p_up > 0.5 AND NOT outcome_up) OR (p_up < 0.5 AND outcome_up)) ORDER BY abs(p_up - 0.5) DESC, as_of DESC LIMIT 8",
            (forecast.version(product),),
        )
    ]  # fmt: skip
    return {
        "as_of": day.isoformat(),
        "product": product,  # night | morning: which forecast the page is showing
        "cutoff": forecast.CUTOFFS[product],
        "market": market,
        "sectors": sect,
        "record": record,
        "misses": misses,
        "labels": predict.LABELS,
        "overnight": _overnight(conn, day),
        "today": _live_moves(
            request, conn
        ),  # the forecast was made after the close of `as_of`: the next session is the one now being traded
    }


@router.get("/levels")
def levels_view(symbol: str, request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Support and resistance, breakout status and the volume-at-price and return histograms for one stock, from its daily bars since its latest split or bonus."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    split = conn.execute(
        "SELECT max(ex_date) FROM corporate_action WHERE instrument_id=%s AND kind IN ('split','bonus') AND status='ok' AND ex_date <= current_date",
        (iid,),
    ).fetchone()
    cut = split[0] if split else None
    bars = conn.execute(
        "SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date, high::float8, low::float8, close::float8, volume::float8, CASE WHEN series='EQ' THEN delivery_qty::float8 END FROM ("
        " SELECT DISTINCT ON (ts) * FROM bar_1d WHERE instrument_id=%s AND source='nse' ORDER BY ts, dataset_version DESC) x"
        " WHERE (ts AT TIME ZONE 'Asia/Kolkata')::date >= coalesce(%s::date, '1900-01-01') ORDER BY ts DESC LIMIT 400", (iid, cut)
    ).fetchall()[::-1]  # fmt: skip
    if not bars:
        raise HTTPException(404, f"no daily bars for {sym}")
    days = [b[0] for b in bars]
    high, low, close, vol = ([b[i] for b in bars] for i in (1, 2, 3, 4))
    pct = [100 * b[5] / b[4] if b[5] is not None and b[4] > 0 else None for b in bars]
    norm = [p for p in pct[-21:-1] if p is not None]
    deliv = (
        pct[-1] / (sum(norm) / len(norm))
        if pct[-1] is not None and norm and sum(norm) > 0
        else None
    )
    out = levels.analyse(high, low, close, vol, deliv)
    if out is None:
        return {
            "symbol": sym,
            "name": name,
            "as_of": days[-1].isoformat(),
            "enough_history": False,
            "bars": len(bars),
        }
    shown = slice(-250, None)
    return {
        "symbol": sym, "name": name, "as_of": days[-1].isoformat(), "enough_history": True, "since_split": cut.isoformat() if cut else None,
        **out, "series": [{"day": d.isoformat(), "close": c} for d, c in zip(days[shown], close[shown], strict=True)],
    }  # fmt: skip


@router.get("/risk-card")
def risk_card_view(
    symbol: str, request: Request, who: CurrentUser, conn: WConn, risk: int = 1000
) -> dict[str, Any]:
    """How far one stock normally moves, its worst dip, its liquidity, the shares that `risk` rupees buys with a 2 ATR stop, and the round-trip cost of that trade."""
    sym = symbol.strip().upper()
    if not 1 <= risk <= 10_000_000:
        raise HTTPException(422, "risk must be between 1 and 10,000,000 rupees")
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL", (sym,)
    ).fetchone()  # fmt: skip
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    loaded = stock_profile.load(conn, iid)
    if loaded is None:
        raise HTTPException(404, f"no daily bars for {sym}")
    base = {"symbol": sym, "name": name, "as_of": loaded.day.isoformat(), "risk": risk}
    p = loaded.profile
    if p is None:
        return {**base, "enough_history": False, "bars": loaded.bars}
    price, adv = Decimal(str(p["price"])), Decimal(str(p["adv_value"]))
    sz = risk_card.size(Decimal(risk), price, Decimal(str(p["stop_distance"])), adv_value=adv)
    qty = int(sz["qty"])  # type: ignore[call-overload]
    ref = max(
        Decimal(qty) * price, Decimal(20_000)
    )  # the cost of a trade this size, or of Rs 20,000 where the risk buys nothing
    cqty = (ref / price).to_integral_value()
    rt = stock_profile.round_trip_pct(conn, day=loaded.day, price=price, qty=cqty, adv=adv)
    share = None if rt is None else risk_card.cost_vs_move(rt, p["atr_pct"])
    return {
        **base, "enough_history": True, **p, "qty": qty, "value": float(sz["value"]),  # type: ignore[arg-type]
        "limited_by": sz["limited_by"], "cost_basis_value": float(cqty * price), "round_trip_pct": rt,
        "cost_vs_atr": share, "cost_words": None if share is None else risk_card.cost_words(share),
    }  # fmt: skip


def _news_item(
    t: str, u: str, s: str, p: datetime, v: Any, sy: list[str], lv: Any, lc: Any
) -> dict[str, Any]:
    label, value, model = news_laya.reading(
        None if v is None else float(v), None if lv is None else float(lv)
    )
    return {
        "title": t, "url": u, "source": s, "published_at": p.isoformat(), "symbols": sy,
        "sentiment": None if v is None else float(v),  # the keyword reading, kept for comparison
        "laya": None if lv is None else float(lv), "laya_confidence": None if lc is None else float(lc),
        "reading": label, "reading_value": value, "reading_model": model,  # the one to show: Laya's where it has one
    }  # fmt: skip


NEWS_COLUMNS = (
    "title, url, source, published_at, sentiment, symbols, laya_sentiment, laya_confidence"
)


@router.get("/news")
def news_view(
    request: Request, who: CurrentUser, conn: WConn, symbol: str | None = None
) -> dict[str, Any]:
    """Recent market headlines, each with one reading (Laya's where it has scored the headline, else the keyword list's, and which), the mood by day over the last week and the stocks
    named most in the last three days. With `symbol`, only the headlines that name that stock (the last 30 days, newest first) and no mood or ranking. Neither reading has been shown to
    predict returns: a gauge to look at, not a signal."""
    now = _st(request).clock.now()
    if symbol is not None:
        sym = symbol.strip().upper()
        rows = conn.execute(
            f"SELECT {NEWS_COLUMNS} FROM news_item WHERE %s = ANY(symbols) AND published_at > %s::timestamptz - interval '30 days' ORDER BY published_at DESC LIMIT 30", (sym, now)
        ).fetchall()  # fmt: skip
        return {
            "items": [_news_item(t, u, s, p, v, sy, lv, lc) for t, u, s, p, v, sy, lv, lc in rows],
            "mood": [],
            "stocks": [],
        }
    rows = conn.execute(
        f"SELECT {NEWS_COLUMNS} FROM news_item WHERE published_at > %s::timestamptz - interval '8 days' ORDER BY published_at DESC",
        (now,),
    ).fetchall()
    items = [
        _news_item(t, u, s, p, v, sy, lv, lc)
        for t, u, s, p, v, sy, lv, lc in conn.execute(
            f"SELECT {NEWS_COLUMNS} FROM news_item ORDER BY published_at DESC LIMIT 30"
        )
    ]
    days: dict[date, list[tuple[str, float]]] = {}
    named: dict[str, list[float]] = {}
    for row in rows:
        p, v, sy, lv = row[3], row[4], row[5], row[6]
        label, value, _ = news_laya.reading(
            None if v is None else float(v), None if lv is None else float(lv)
        )
        if label is None or value is None:
            continue
        days.setdefault(p.astimezone(IST).date(), []).append((label, value))
        if p > now - timedelta(days=3):
            for sym_ in sy:
                named.setdefault(sym_, []).append(value)
    mood = [
        {"day": d.isoformat(), "avg": sum(v for _, v in xs) / len(xs), "n": len(xs), "positive": sum(1 for lab, _ in xs if lab == "positive"), "negative": sum(1 for lab, _ in xs if lab == "negative")}
        for d, xs in sorted(days.items())
    ]  # fmt: skip
    ranked = sorted(named.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:8]
    stocks = [{"symbol": k, "mentions": len(v), "avg": sum(v) / len(v)} for k, v in ranked]
    return {"items": items, "mood": mood, "stocks": stocks}


@router.get("/score")
def score_view(symbol: str, request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """One stock's swing score today with its four parts, the setup flags and reasons, and its score history (weekly, then daily from the nightly job)."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    snap = conn.execute(
        "SELECT row FROM screener_snapshot WHERE instrument_id=%s", (iid,)
    ).fetchone()
    today = snap[0] if snap else {}
    hist = [
        {"day": d.isoformat(), "score": float(s)}
        for d, s in conn.execute(
            "SELECT day, score FROM (SELECT day, score FROM stock_score_history WHERE instrument_id=%s ORDER BY day DESC LIMIT 160) x ORDER BY day", (iid,)
        )
    ]  # fmt: skip
    comps = {
        k: _num(today.get(f"score_{k}"))
        for k in ("trend", "participation", "smart_money", "quality")
    }
    return {
        "symbol": sym, "name": name, "as_of": today.get("as_of"), "score": _num(today.get("score")), "components": comps,
        "setup": today.get("setup"), "why": today.get("score_why"), "history": hist,
        "scored": today.get("score") is not None,
    }  # fmt: skip


def _odds_kind(kind: str) -> str:
    if kind not in rise_odds.KINDS:
        raise HTTPException(422, f"kind must be one of {sorted(rise_odds.KINDS)}")
    return kind


@router.get("/rise-odds")
def rise_odds_view(symbol: str, who: CurrentUser, conn: WConn, kind: str = "rel") -> dict[str, Any]:
    """One stock's rise odds, today and for the last ~3 years (walk-forward: each day as its model could have said it then). `kind=rel`: the chance (and its rank among the stocks scored that day) of beating
    the median stock over the next 5 sessions; `kind=up`: the chance of closing higher 5 sessions on, from the stock's own history."""
    kind = _odds_kind(kind)
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    rows = conn.execute(
        "SELECT day, prob, pct, model_version FROM rise_odds WHERE instrument_id=%s AND horizon=%s AND kind=%s ORDER BY day DESC LIMIT 800",
        (iid, rise_odds.HORIZON, kind),
    ).fetchall()
    hist = [
        {"day": d.isoformat(), "prob": round(float(p), 4), "pct": round(float(c), 1)}
        for d, p, c, _ in reversed(rows)
    ]
    return {
        "symbol": sym, "name": name, "horizon": rise_odds.HORIZON, "kind": kind, "scored": bool(rows),
        "latest": hist[-1] if hist else None, "history": hist, "model_version": rows[0][3] if rows else None,
    }  # fmt: skip


@router.get("/base-patterns")
def base_patterns_view(
    symbol: str, request: Request, who: CurrentUser, conn: WConn, start: date, adjust: str = "none"
) -> dict[str, Any]:
    """Every base pattern (tight base, flat base, cup with handle, pullback to the 21/50 EMA) recognised on one stock's daily bars from `start` on, on the same bars and price basis the chart draws
    (`adjust`), each with its buy-above and stop prices and what became of the order. The detector looks 130+ bars back, so bars from a year and a half before `start` are read."""
    if adjust not in ("none", "split", "total_return"):
        raise HTTPException(422, "adjust must be none, split or total_return")
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    bars = queries.instrument_bars(
        conn,
        row[0],
        start - timedelta(days=600),
        _st(request).clock.now().astimezone(IST).date(),
        adjust,
    )["bars"]
    days = [b["date"] for b in bars]
    found = base_patterns.find(
        [float(b["high"]) for b in bars],
        [float(b["low"]) for b in bars],
        [float(b["close"]) for b in bars],
        [float(b["volume"]) for b in bars],
    )
    inside = [f for f in found if days[f.signal] >= start.isoformat()]
    keep = sorted(
        (f for k in base_patterns.KINDS for f in [x for x in inside if x.kind == k][-6:]),
        key=lambda f: f.signal,
    )  # the newest six of each kind: more would bury the chart
    return {
        "symbol": sym,
        "patterns": [
            {
                "kind": f.kind, "label": base_patterns.LABEL[f.kind], "bearish": base_patterns.bearish(f.kind), "state": f.state,
                "start": days[f.start], "signal": days[f.signal], "filled": days[f.fill] if f.fill is not None else None,
                "end": days[min(f.signal + base_patterns.VALID, len(days) - 1)],
                "trigger": f.trigger, "stop": f.stop,
                "lines": [[{"day": days[i], "price": px} for i, px in ln] for ln in f.lines],
            }
            for f in keep
        ],
    }  # fmt: skip


@router.get("/rise-odds/top")
def rise_odds_top(
    who: CurrentUser, conn: WConn, limit: int = 20, side: str = "top", kind: str = "rel"
) -> dict[str, Any]:
    """The stocks the model rates most likely to 'yes' (`side=top`) or most likely to 'no' (`side=bottom`) on the newest day scored: for `kind=rel` beating or lagging the median stock over the next
    5 sessions, for `kind=up` closing higher or lower 5 sessions on."""
    kind = _odds_kind(kind)
    if side not in ("top", "bottom"):
        raise HTTPException(422, "side must be top or bottom")
    day = conn.execute(
        "SELECT max(day) FROM rise_odds WHERE horizon=%s AND kind=%s", (rise_odds.HORIZON, kind)
    ).fetchone()
    if day is None or day[0] is None:
        return {
            "day": None,
            "horizon": rise_odds.HORIZON,
            "kind": kind,
            "side": side,
            "model_version": None,
            "items": [],
        }
    order = "DESC" if side == "top" else "ASC"
    rows = conn.execute(
        "SELECT i.instrument_id, i.symbol, i.name, r.prob, r.pct, r.model_version FROM rise_odds r JOIN instrument i USING (instrument_id)"
        f" WHERE r.day=%s AND r.horizon=%s AND r.kind=%s AND i.delisted_on IS NULL ORDER BY r.prob {order}, i.symbol LIMIT %s",  # noqa: S608 (order is one of two fixed words)
        (day[0], rise_odds.HORIZON, kind, max(1, min(limit, 100))),
    ).fetchall()
    return {
        "day": day[0].isoformat(), "horizon": rise_odds.HORIZON, "kind": kind, "side": side, "model_version": rows[0][5] if rows else None,
        "items": [{"instrument_id": i, "symbol": s, "name": n, "prob": round(float(p), 4), "pct": round(float(c), 1)} for i, s, n, p, c, _ in rows],
    }  # fmt: skip


@router.get("/rise-odds/history")
def rise_odds_history(
    who: CurrentUser, conn: WConn, kind: str = "rel", day: date | None = None
) -> dict[str, Any]:
    """One past scored day's top and bottom picks and how each did over the sessions since (newest scored day when `day` is not one of the last 40 scored days)."""
    return rise_history.history(conn, kind=_odds_kind(kind), day=day)


@router.get("/rise-odds/latest")
def rise_odds_latest(ids: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """The newest rise odds of each listed stock (both kinds), for the column every stock list shows. `ids` is a comma list of instrument ids (at most 300); a stock never scored is absent."""
    try:
        want = sorted({int(x) for x in ids.split(",") if x.strip()})[:300]
    except ValueError as e:
        raise HTTPException(422, "ids must be whole numbers separated by commas") from e
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, kind) instrument_id, kind, day, prob, pct FROM rise_odds WHERE instrument_id = ANY(%s) AND horizon=%s ORDER BY instrument_id, kind, day DESC",
        (want, rise_odds.HORIZON),
    ).fetchall()
    items: dict[str, dict[str, Any]] = {}
    for iid, kind, day, prob, pct in rows:
        items.setdefault(str(iid), {})[kind] = {
            "day": day.isoformat(),
            "prob": round(float(prob), 4),
            "pct": round(float(pct), 1),
        }
    return {"horizon": rise_odds.HORIZON, "items": items}


def _hold_row(
    day: Any, action: str, rank: float, prob: float, in_pos: bool, entry: Any
) -> dict[str, Any]:
    return {
        "day": day.isoformat(),
        "action": action,
        "rank_pct": round(float(rank), 1),
        "prob": round(float(prob), 4),
        "in_position": bool(in_pos),
        "entry_day": entry.isoformat() if entry else None,
    }


@router.get("/hold-signal")
def hold_signal_view(symbol: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """One stock's hold signal: today's call and every BUY and SELL day since 2022 (the chart draws them), each as the frozen rule would have called it then. See algo/market/hold_signal.py for the rule and its evidence."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    newest = conn.execute(
        "SELECT day, action, rank_pct, prob, in_position, entry_day, model_version FROM hold_signal WHERE instrument_id=%s ORDER BY day DESC LIMIT 1",
        (iid,),
    ).fetchone()
    marks = conn.execute(
        "SELECT day, action, rank_pct FROM hold_signal WHERE instrument_id=%s AND action IN ('BUY','SELL') ORDER BY day",
        (iid,),
    ).fetchall()
    return {
        "symbol": sym, "name": name, "scored": newest is not None,
        "latest": None if newest is None else _hold_row(*newest[:6]), "model_version": None if newest is None else newest[6],
        "marks": [{"day": d.isoformat(), "action": a, "rank_pct": round(float(r), 1)} for d, a, r in marks],
        "rule": {"buy_at": hold_signal.BUY_AT, "sell_at": hold_signal.SELL_AT, "max_positions": hold_signal.MAX_POSITIONS},
    }  # fmt: skip


@router.get("/momentum-signal")
def momentum_signal_view(symbol: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """One stock's momentum x delivery signal: its newest call and every BUY and SELL day (the chart draws them), as the frozen rule called them. See algo/market/momentum_signal.py for the rule and its evidence (it did not replicate on the 2025-26 holdout)."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    newest = conn.execute(
        "SELECT day, action, in_position, entry_day FROM momentum_signal WHERE instrument_id=%s ORDER BY day DESC LIMIT 1",
        (iid,),
    ).fetchone()
    marks = conn.execute(
        "SELECT day, action, rank_pct FROM momentum_signal WHERE instrument_id=%s AND action IN ('BUY','SELL') ORDER BY day",
        (iid,),
    ).fetchall()
    return {
        "symbol": sym, "name": name, "scored": newest is not None,
        "latest": None if newest is None else {"day": newest[0].isoformat(), "action": newest[1], "in_position": bool(newest[2]), "entry_day": newest[3].isoformat() if newest[3] else None},
        "marks": [{"day": d.isoformat(), "action": a, "rank_pct": None if r is None else round(float(r), 1)} for d, a, r in marks],
        "rule": {"version": momentum_signal.RULE_VERSION, "slots": momentum_signal.SLOTS, "delivery_floor": momentum_signal.DELIVERY_FLOOR, "dma": momentum_signal.DMA},
    }  # fmt: skip


@router.get("/rise-tilt")
def rise_tilt_view(symbol: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """One stock's rise-odds basket signal (rule D): its newest call and every BUY and SELL day (the chart draws them), as the frozen weekly rule called them. See algo/market/rise_tilt.py for the rule and its evidence
    (development data only: not separable from the equal-weight basket, and it loses at double the trading cost)."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    newest = conn.execute(
        "SELECT day, action, in_position, entry_day, pct FROM rise_tilt_signal WHERE instrument_id=%s ORDER BY day DESC LIMIT 1",
        (iid,),
    ).fetchone()
    marks = conn.execute(
        "SELECT day, action, pct FROM rise_tilt_signal WHERE instrument_id=%s AND action IN ('BUY','SELL') ORDER BY day",
        (iid,),
    ).fetchall()
    return {
        "symbol": sym, "name": name, "scored": newest is not None,
        "latest": None if newest is None else {"day": newest[0].isoformat(), "action": newest[1], "in_position": bool(newest[2]), "entry_day": newest[3].isoformat() if newest[3] else None, "rank_pct": None if newest[4] is None else round(float(newest[4]), 1)},
        "marks": [{"day": d.isoformat(), "action": a, "rank_pct": None if p is None else round(float(p), 1)} for d, a, p in marks],
        "rule": {"version": rise_tilt.RULE_VERSION, "buy_at": rise_tilt.BUY_PCT, "keep_at": rise_tilt.KEEP_PCT, "cadence": "first session of each week"},
    }  # fmt: skip


@router.get("/hold-signal/latest")
def hold_signal_latest(ids: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """The newest hold signal of each listed stock, for the column every stock list shows. `ids` is a comma list of instrument ids (at most 300); a stock never scored (not in the fixed universe) is absent."""
    try:
        want = sorted({int(x) for x in ids.split(",") if x.strip()})[:300]
    except ValueError as e:
        raise HTTPException(422, "ids must be whole numbers separated by commas") from e
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id) instrument_id, day, action, rank_pct, prob, in_position, entry_day FROM hold_signal WHERE instrument_id = ANY(%s) ORDER BY instrument_id, day DESC",
        (want,),
    ).fetchall()
    return {"items": {str(i): _hold_row(d, a, r, p, ip, e) for i, d, a, r, p, ip, e in rows}}


@router.get("/hold-signal/today")
def hold_signal_today(who: CurrentUser, conn: WConn, limit: int = 20) -> dict[str, Any]:
    """The day's recommendation from the rule: the stocks to BUY at the next open (best chance first), the held ones to SELL, and how many are held. Not advice and not an order: the rule's own calls, long only."""
    day = conn.execute("SELECT max(day) FROM hold_signal").fetchone()
    cap = max(1, min(limit, 100))
    empty: dict[str, Any] = {"day": None, "model_version": None, "scored": 0, "buy_at": hold_signal.BUY_AT, "sell_at": hold_signal.SELL_AT, "max_positions": hold_signal.MAX_POSITIONS,
                             "counts": {"buy": 0, "sell": 0, "hold": 0, "in_position": 0}, "buy": [], "sell": [], "holding": []}  # fmt: skip
    if day is None or day[0] is None:
        return empty
    d = day[0]
    rows = conn.execute(
        "SELECT h.instrument_id, i.symbol, i.name, h.action, h.rank_pct, h.prob, h.in_position, h.entry_day, h.model_version FROM hold_signal h JOIN instrument i USING (instrument_id) WHERE h.day=%s AND i.delisted_on IS NULL",
        (d,),
    ).fetchall()
    ids = [r[0] for r in rows if r[3] in ("BUY", "SELL") or r[6]]
    close = {
        int(i): float(c)
        for i, c in conn.execute(
            "SELECT DISTINCT ON (instrument_id) instrument_id, close::float8 FROM bar_1d WHERE source='kite' AND instrument_id = ANY(%s) AND ts >= %s::date AND ts < %s::date + 1 ORDER BY instrument_id, ts DESC, dataset_version DESC",
            (ids, d, d),
        ).fetchall()
    }

    def item(r: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "instrument_id": r[0],
            "symbol": r[1],
            "name": r[2],
            "action": r[3],
            "rank_pct": round(float(r[4]), 1),
            "prob": round(float(r[5]), 4),
            "entry_day": r[7].isoformat() if r[7] else None,
            "close": close.get(r[0]),
        }

    buys = sorted((r for r in rows if r[3] == "BUY"), key=lambda r: (-r[5], r[1]))
    sells = sorted((r for r in rows if r[3] == "SELL"), key=lambda r: (r[4], r[1]))
    held = sorted((r for r in rows if r[6]), key=lambda r: (-r[4], r[1]))
    return {
        "day": d.isoformat(), "model_version": rows[0][8] if rows else None, "scored": len(rows), "buy_at": hold_signal.BUY_AT, "sell_at": hold_signal.SELL_AT, "max_positions": hold_signal.MAX_POSITIONS,
        "counts": {"buy": len(buys), "sell": len(sells), "hold": sum(1 for r in rows if r[3] == "HOLD"), "in_position": len(held)},
        "buy": [item(r) for r in buys[:cap]], "sell": [item(r) for r in sells[:cap]], "holding": [item(r) for r in held[:cap]],
    }  # fmt: skip


def _rank_rule() -> dict[str, Any]:
    return {
        "max_positions": rank_signal.MAX_POSITIONS,
        "keep_top": rank_signal.KEEP_TOP,
        "confirm": rank_signal.CONFIRM,
        "horizon": rank_signal.HORIZON,
    }


def _rank_point(
    day: Any, action: str, rank: Any, score_: Any, in_pos: bool, entry: Any, signals: int
) -> dict[str, Any]:
    return {
        "day": day.isoformat(), "action": action, "rank_pct": None if rank is None else round(float(rank), 1),
        "score": None if score_ is None else round(float(score_), 4), "in_position": bool(in_pos),
        "entry_day": entry.isoformat() if entry else None, "sell_signals": int(signals),
    }  # fmt: skip


@router.get("/rank-signal")
def rank_signal_view(symbol: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """One stock's rank signal: today's call and every BUY and SELL day since 2019 (the chart draws them), each as the frozen rule called it then. See algo/market/rank_signal.py for the rule and its evidence."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    newest = conn.execute(
        "SELECT day, action, rank_pct, score, in_position, entry_day, sell_signals, model_version FROM rank_signal WHERE instrument_id=%s ORDER BY day DESC LIMIT 1",
        (iid,),
    ).fetchone()
    marks = conn.execute(
        "SELECT day, action, rank_pct FROM rank_signal WHERE instrument_id=%s AND action IN ('BUY','SELL') ORDER BY day",
        (iid,),
    ).fetchall()
    return {
        "symbol": sym, "name": name, "scored": newest is not None,
        "latest": None if newest is None else _rank_point(*newest[:7]), "model_version": None if newest is None else newest[7],
        "marks": [{"day": d.isoformat(), "action": a, "rank_pct": None if r is None else round(float(r), 1)} for d, a, r in marks],
        "rule": _rank_rule(),
    }  # fmt: skip


@router.get("/rank-signal/today")
def rank_signal_today(who: CurrentUser, conn: WConn, limit: int = 20) -> dict[str, Any]:
    """The day's calls of the rule: the stocks to BUY at the next open (best first), the held ones to SELL (the second sell signal in a row) and to WATCH
    (the first), and what the rule holds. Not advice and not an order: the rule's own calls, long only."""
    day = conn.execute("SELECT max(day) FROM rank_signal").fetchone()
    cap = max(1, min(limit, 100))
    counts = {"buy": 0, "sell": 0, "watch": 0, "hold": 0, "in_position": 0}
    empty: dict[str, Any] = {"day": None, "model_version": None, "scored": 0, "rule": _rank_rule(), "counts": counts, "buy": [], "sell": [], "watch": [], "holding": []}  # fmt: skip
    if day is None or day[0] is None:
        return empty
    d = day[0]
    rows = conn.execute(
        "SELECT r.instrument_id, i.symbol, i.name, r.action, r.rank_pct, r.score, r.in_position, r.entry_day, r.sell_signals, r.model_version"
        " FROM rank_signal r JOIN instrument i USING (instrument_id) WHERE r.day=%s AND i.delisted_on IS NULL",
        (d,),
    ).fetchall()
    ids = [r[0] for r in rows if r[3] != "NONE"]
    close = {
        int(i): float(c)
        for i, c in conn.execute(
            "SELECT DISTINCT ON (instrument_id) instrument_id, close::float8 FROM bar_1d WHERE source='kite' AND instrument_id = ANY(%s) AND ts >= %s::date AND ts < %s::date + 1 ORDER BY instrument_id, ts DESC, dataset_version DESC",
            (ids, d, d),
        ).fetchall()
    }

    def item(r: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "instrument_id": r[0], "symbol": r[1], "name": r[2], "action": r[3], "rank_pct": None if r[4] is None else round(float(r[4]), 1),
            "score": None if r[5] is None else round(float(r[5]), 4), "entry_day": r[7].isoformat() if r[7] else None, "sell_signals": int(r[8]),
            "close": close.get(r[0]),
        }  # fmt: skip

    def rank_of(r: tuple[Any, ...]) -> float:
        return (
            -1.0 if r[4] is None else float(r[4])
        )  # a stock that left the universe has no rank: the weakest

    buys = sorted((r for r in rows if r[3] == "BUY"), key=lambda r: (-float(r[5]), r[1]))
    sells = sorted((r for r in rows if r[3] == "SELL"), key=lambda r: (rank_of(r), r[1]))
    watch = sorted((r for r in rows if r[3] == "WATCH"), key=lambda r: (rank_of(r), r[1]))
    held = sorted((r for r in rows if r[6]), key=lambda r: (-rank_of(r), r[1]))
    return {
        "day": d.isoformat(), "model_version": next((r[9] for r in rows), None), "scored": sum(1 for r in rows if r[4] is not None), "rule": _rank_rule(),
        "counts": {"buy": len(buys), "sell": len(sells), "watch": len(watch), "hold": sum(1 for r in rows if r[3] == "HOLD"), "in_position": len(held)},
        "buy": [item(r) for r in buys[:cap]], "sell": [item(r) for r in sells[:cap]], "watch": [item(r) for r in watch[:cap]], "holding": [item(r) for r in held[:cap]],
    }  # fmt: skip


@router.get("/rise-odds/effect")
def rise_odds_effect(symbol: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """How the stock's price moved over the 5 sessions after its high and low rise-odds days (its own history, both kinds). A description of this stock, not a forecast."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    cut = conn.execute(
        "SELECT max(ex_date) FROM corporate_action WHERE instrument_id=%s AND kind IN ('split','bonus') AND status='ok' AND ex_date <= current_date",
        (iid,),
    ).fetchone()
    closes = [
        (d, float(c))
        for d, c in conn.execute(
            "SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date, close FROM (SELECT DISTINCT ON (ts) * FROM bar_1d WHERE instrument_id=%s AND source='nse' ORDER BY ts, dataset_version DESC) x"
            " WHERE (ts AT TIME ZONE 'Asia/Kolkata')::date >= coalesce(%s::date, '1900-01-01') ORDER BY ts",
            (iid, cut[0] if cut else None),
        )
    ]  # since the latest split or bonus: earlier prices are not comparable
    out: dict[str, Any] = {"symbol": sym, "name": name}
    for kind in sorted(rise_odds.KINDS):
        scores = [
            (d, float(p))
            for d, p in conn.execute(
                "SELECT day, prob FROM rise_odds WHERE instrument_id=%s AND horizon=%s AND kind=%s ORDER BY day",
                (iid, rise_odds.HORIZON, kind),
            )
        ]
        out[kind] = rise_effect.effect(scores, closes)
    return out


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 2)


@router.get("/context")
def stock_context(symbol: str, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Where one stock stands today, described and not predicted (scripts/study_conditions.py found no direction edge, only that the market regime mattered a little): the Nifty 50 regime, the stock's sector against the whole market over 20 sessions
    (medians, so one split cannot drag them), the stock against Nifty and its sector over 60 sessions, its RSI, ADX and 20/50 EMA trend, and plain breakout / extension facts about the latest completed candle (`context.breakout_facts`; never what happens next). A split or bonus in the last 70 sessions withholds the stock's own numbers (the bars are not adjusted)."""
    sym = symbol.strip().upper()
    row = conn.execute(
        "SELECT instrument_id, name FROM instrument WHERE asset_class='equity' AND symbol=%s AND delisted_on IS NULL",
        (sym,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"no listed stock {sym}")
    iid, name = row
    bars = conn.execute(
        "SELECT d, h, l, c FROM (SELECT DISTINCT ON (ts) (ts AT TIME ZONE 'Asia/Kolkata')::date AS d, ts, high::float8 AS h, low::float8 AS l, close::float8 AS c FROM bar_1d"
        " WHERE instrument_id=%s AND source='nse' AND series='EQ' ORDER BY ts DESC, dataset_version DESC LIMIT 300) x ORDER BY d",
        (iid,),
    ).fetchall()
    out: dict[str, Any] = {
        "symbol": sym,
        "name": name,
        "as_of": None,
        "regime": None,
        "sector": None,
        "strength": None,
        "momentum": None,
        "breakout": None,
        "adjusted": False,
    }
    if not bars:
        return out
    as_of = bars[-1][0]
    out["as_of"] = as_of.isoformat()
    nifty = conn.execute(
        "SELECT trade_date, close::float8 FROM (SELECT trade_date, close FROM index_bar_1d WHERE symbol='NIFTY 50' AND trade_date <= %s ORDER BY trade_date DESC LIMIT 260) x ORDER BY trade_date",
        (as_of,),
    ).fetchall()
    nc = [float(c) for _, c in nifty]
    label = context.regime(nc)
    if label is not None:
        out["regime"] = {
            "label": label,
            "nifty_close": round(nc[-1], 2),
            "as_of": nifty[-1][0].isoformat(),
        }
    split = conn.execute(
        "SELECT 1 FROM corporate_action WHERE instrument_id=%s AND kind IN ('split','bonus') AND status='ok' AND ex_date > %s LIMIT 1",
        (iid, bars[-70][0] if len(bars) >= 70 else bars[0][0]),
    ).fetchone()
    out["adjusted"] = split is not None
    closes = [b[3] for b in bars]
    if not out["adjusted"]:
        a = context.adx([b[1] for b in bars], [b[2] for b in bars], closes)
        facts = context.breakout_facts([b[1] for b in bars], [b[2] for b in bars], closes)
        out["breakout"] = {k: (_r(v) if isinstance(v, float) else v) for k, v in facts.items()}
        out["momentum"] = {
            "rsi": _r(notes.rsi(closes)),
            "adx": _r(a),
            "adx_label": context.adx_label(a),
            "ema_trend": context.ema_trend(closes),
        }
    # the sector against the market: every stock's close on the last day, 20 and 60 Nifty sessions before it
    sector_of = sectors_data.sectors_on(conn, as_of)
    mine = sector_of.get(int(iid))
    days = [d for d, _ in nifty]
    if mine is not None and len(days) > 60:
        want = [days[-1], days[-21], days[-61]]
        px: dict[int, dict[date, float]] = {}
        for i, d, c in conn.execute(
            "SELECT DISTINCT ON (instrument_id, d) instrument_id, d, c FROM (SELECT instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date AS d, close::float8 AS c, dataset_version FROM bar_1d"
            " WHERE source='nse' AND series='EQ' AND (ts AT TIME ZONE 'Asia/Kolkata')::date = ANY(%s)) x ORDER BY instrument_id, d, dataset_version DESC",
            (want,),
        ):
            px.setdefault(int(i), {})[d] = c

        def rets(k: int) -> tuple[list[float], list[float]]:
            allr, secr = [], []
            for i, v in px.items():
                if want[0] in v and want[k] in v and v[want[k]] > 0:
                    r = 100 * (v[want[0]] / v[want[k]] - 1)
                    allr.append(r)
                    if sector_of.get(i) == mine:
                        secr.append(r)
            return secr, allr

        sv = context.sector_view(*rets(1))
        if sv is not None:
            out["sector"] = {
                "name": mine,
                "n": len(rets(1)[0]),
                "window": 20,
                "sector_ret": _r(sv[0]),
                "market_ret": _r(sv[1]),
                "verdict": sv[2],
            }
        s60 = rets(2)[0]
        if not out["adjusted"]:
            out["strength"] = {
                "ret_60d": _r(context.ret(closes, 60)),
                "nifty_ret_60d": _r(context.ret(nc, 60)),
                "sector_ret_60d": _r(median(s60)) if s60 else None,
            }
    return out


def _groups(
    request: Request, conn: Any, by: str
) -> tuple[dict[str, list[int]], dict[str, str | None], list[int]]:
    """The groups of stocks to analyse and the market universe: (group name -> instrument ids, group name -> index symbol or None, universe ids).
    by='industry': the NSE industry groups of the Nifty 500 list, the market being that list. by='index': the constituents of each sector index (the names the sector panel shows; they may overlap, a bank index sits inside the financial one)."""
    if by not in ("industry", "index"):
        raise HTTPException(422, "by must be industry or index")
    sector_of = sectors_data.sectors_on(conn, _st(request).clock.now().astimezone(IST).date())
    universe = sorted(sector_of)
    if by == "industry":
        members: dict[str, list[int]] = {}
        for iid, sec in sector_of.items():
            members.setdefault(sec, []).append(iid)
        return members, dict.fromkeys(members), universe
    lake = getattr(request.app.state, "lake", Path("data/lake"))
    listed = {sym: index_members_data.members(lake, sym) for sym in sectors.SECTORS}
    isins = [m.isin for v in listed.values() if v is not None for m in v[1]]
    by_isin = dict(
        conn.execute("SELECT isin, instrument_id FROM instrument WHERE asset_class='equity' AND isin = ANY(%s)", (isins,)).fetchall()
    )  # fmt: skip
    out: dict[str, list[int]] = {}
    symbol_of: dict[str, str | None] = {}
    for sym, name in sectors.SECTORS.items():
        got = listed[sym]
        if got is not None:
            out[name] = [int(by_isin[m.isin]) for m in got[1] if m.isin in by_isin]
            symbol_of[name] = sym
    return (
        out,
        symbol_of,
        sorted({i for ids in out.values() for i in ids}),
    )  # the market is the stocks the sector indices hold: the whole Nifty 500 median is dragged down by small stocks no sector index holds, which made nearly every sector look ahead


@router.get("/industries")
def industries_view(
    request: Request, who: CurrentUser, conn: WConn, by: str = "industry"
) -> dict[str, Any]:
    """Breadth inside each group of stocks (`by`: the NSE industry groups of the Nifty 500, or the constituents of each sector index): how many stocks are above their 50 and 200-day averages and rose today,
    the median 1-month move, the average swing score and the best-scored names, medians of the fundamentals and flows, from today's screener table."""
    members, symbol_of, _ = _groups(request, conn, by)
    rows = conn.execute("SELECT instrument_id, row FROM screener_snapshot").fetchall()
    row_of = {
        int(iid): {**r, "_id": int(iid)} for iid, r in rows
    }  # the id travels with the row: the stored JSON need not carry it
    groups = {name: [row_of[i] for i in ids if i in row_of] for name, ids in members.items()}
    groups = {name: rs for name, rs in groups.items() if rs}
    today = datetime.combine(_st(request).clock.now().astimezone(IST).date(), time(0), IST)
    live: dict[int, float] = {  # each stock's change today against yesterday's close, from the live quotes
        int(i): float((ltp - prev) / prev * 100)
        for i, ltp, prev in conn.execute(
            "SELECT instrument_id, ltp, prev_close FROM live_quote WHERE updated_at >= %s AND prev_close > 0 AND ltp > 0", (today,)
        )
    }  # fmt: skip
    out = []
    for name, rs in groups.items():
        moves = [live[r["_id"]] for r in rs if r["_id"] in live]

        def share(key: str, test: Any, rs: list[dict[str, Any]] = rs) -> float | None:
            have = [_num(r.get(key)) for r in rs if r.get(key) is not None]
            return (
                None
                if not have
                else 100.0 * sum(1 for v in have if v is not None and test(v)) / len(have)
            )

        # "Up today" is today's LIVE move. The snapshot's chg_1d is the previous session's, so it stands in only while live prices cover less than half of the group, and the answer says so.
        live_covers = len(moves) * 2 >= len(rs)
        basis = "live" if live_covers else "last close"
        up_today = (
            100.0 * sum(1 for m in moves if m > 0) / len(moves)
            if live_covers
            else share("chg_1d", lambda v: v > 0)
        )
        m1 = sorted(v for v in (_num(r.get("chg_1m")) for r in rs) if v is not None)
        scored = [(float(r["score"]), r["symbol"]) for r in rs if r.get("score") is not None]
        out.append({
            "name": name, "symbol": symbol_of.get(name), "stocks": len(rs), "above_50": share("price_vs_sma50", lambda v: v > 0), "above_200": share("price_vs_sma200", lambda v: v > 0),
            "up_today": up_today, "up_today_basis": basis, "median_1m": m1[len(m1) // 2] if m1 else None,
            "avg_score": sum(s for s, _ in scored) / len(scored) if scored else None, "scored": len(scored),
            "top": [sym for _, sym in sorted(scored, reverse=True)[:3]],
            "live_change": sum(moves) / len(moves) if moves else None, "live_up": sum(1 for m in moves if m > 0), "live_down": sum(1 for m in moves if m < 0),
            "fundamentals": industry_stats.summarize(rs),
        })  # fmt: skip
    out.sort(key=lambda g: -float(g["avg_score"]) if isinstance(g["avg_score"], float) else 1.0)
    return {"as_of": max((r["as_of"] for _, r in rows), default=None), "industries": out}


ROTATION_FROM = date(
    2019, 6, 1
)  # a little over six years: five full calendar years of history plus the lookback behind the first of them


def _rotation_panel(conn: Any, ids: list[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Kite (split-adjusted) closes and traded values, days x stocks, of the given stocks. A stock's history before its last unexplained one-day jump (over 4x or under a quarter) is dropped:
    Kite's adjustment of a few schemes of arrangement is wrong (same guard as the hold signal)."""
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, close::float8, volume::float8 FROM bar_1d"
        " WHERE source='kite' AND instrument_id = ANY(%s) AND ts >= %s::date ORDER BY instrument_id, ts, dataset_version DESC", (ids, ROTATION_FROM)
    ).fetchall()  # fmt: skip
    df = pd.DataFrame(rows, columns=["iid", "d", "c", "v"])
    df["d"] = pd.to_datetime(df["d"])
    close = df.pivot(index="d", columns="iid", values="c").sort_index()
    vol = df.pivot(index="d", columns="iid", values="v").reindex(close.index)
    jump = (close / close.shift(1)).pipe(lambda r: (r > 4) | (r < 0.25))
    for c in close.columns[jump.any()]:
        close.loc[: jump.index[jump[c]][-1], c] = float("nan")
    return close, close * vol


@router.get("/rotation")
def rotation_view(
    request: Request, who: CurrentUser, conn: WConn, by: str = "industry"
) -> dict[str, Any]:
    """Which groups of stocks (`by`: NSE industry groups, or sector indices) are ahead of the market and which lag, over five years: relative strength over 1, 3, 6 and 12 months, a phase
    (strong, fading, recovering, weak), the history by quarter and year, and a plain-words summary. From split-adjusted closes; worked out once per bar day and kept on the app."""
    now = _st(request).clock.now()
    day = now.astimezone(IST).date()
    latest = conn.execute(
        "SELECT max((ts AT TIME ZONE 'Asia/Kolkata')::date) FROM bar_1d WHERE source='kite'"
    ).fetchone()
    cache = request.app.state.__dict__.setdefault("rotation_cache", {})
    key = (None if latest is None else latest[0], day, by)
    if (
        cache.get(by, {}).get("key") == key
    ):  # ponytail: no lock, two first requests may both compute; harmless, same answer
        return cast("dict[str, Any]", cache[by]["value"])
    members, symbol_of, universe = _groups(request, conn, by)
    empty: dict[str, Any] = {"as_of": None, "industries": [], "skipped": [], "summary": None}
    if not universe:
        return empty
    wanted = sorted({*universe, *(i for ids in members.values() for i in ids)})
    close, traded = _rotation_panel(conn, wanted)
    out = industry_trend.analyse(close, traded, members, universe)
    if out is None:
        value = empty
    else:
        for g in out["industries"]:
            g["symbol"] = symbol_of.get(g["name"])
        value = {**out, "summary": industry_trend.summarise(out)}
    cache[by] = {"key": key, "value": value}
    return value


@router.get("/sector-stocks")
def sector_stocks(symbol: str, request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """The stocks of one sector index with how each stands against the rest of its sector (return minus the sector's median over 1, 3, 6 and 12 months, rank by 6 months) and the
    fundamentals and flows from today's screener row: who leads inside the sector and who lags."""
    members, symbol_of, _ = _groups(request, conn, "index")
    name = next((n for n, s in symbol_of.items() if s == symbol), None)
    if name is None:
        raise HTTPException(404, f"{symbol} is not one of the sector indices")
    ids = members[name]
    close, _ = _rotation_panel(conn, ids)
    strength = industry_trend.member_strength(close, ids)
    names: dict[int, str] = dict(
        conn.execute(
            "SELECT instrument_id, symbol FROM instrument WHERE instrument_id = ANY(%s)", (ids,)
        ).fetchall()
    )
    rows = {
        int(i): r
        for i, r in conn.execute(
            "SELECT instrument_id, row FROM screener_snapshot WHERE instrument_id = ANY(%s)", (ids,)
        ).fetchall()
    }
    stocks = []
    for i in ids:
        r, st = rows.get(i, {}), strength.get(i, {})
        stocks.append({
            "instrument_id": i, "symbol": names.get(i, ""), "rank6": st.get("rank6"),
            "rs": {k: st.get(k) for k in ("m1", "m3", "m6", "m12")},
            "pe": _num(r.get("pe")), "roe": _num(r.get("roe")), "profit_growth": _num(r.get("profit_growth_ttm")), "revenue_growth": _num(r.get("revenue_growth_ttm")),
            "delivery": _num(r.get("delivery_vs_avg")), "fii": _num(r.get("fii_change")), "dii": _num(r.get("dii_change")), "insider_buys": _num(r.get("insider_buys_90d")), "score": _num(r.get("score")),
        })  # fmt: skip
    return {
        "symbol": symbol,
        "name": name,
        "as_of": None if close.empty else close.index[-1].date().isoformat(),
        "stocks": stocks,
    }


NOTES_TTL = timedelta(seconds=60)
MAX_NOTE_IDS = stock_notes.MAX_IDS


@router.get("/notes")
def notes_view(ids: str, request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Short facts worth noticing about each stock (`ids`: comma separated instrument ids, at most 60): a breakout or a stock about to break, an inside bar, a volume or delivery
    surge, a new 52-week high, news, an upcoming ex-date, deals and insider trades. Facts about the chart and the tape, not signals. Worked out at most once a minute per list."""
    try:
        want = sorted({int(x) for x in ids.split(",") if x.strip()})[:MAX_NOTE_IDS]
    except ValueError:
        raise HTTPException(400, "ids must be integers separated by commas") from None
    now = _st(request).clock.now()
    with _notes_lock:
        cache: dict[tuple[int, ...], tuple[datetime, dict[int, list[Any]]]] = (
            request.app.state.__dict__.setdefault("notes_cache", {})
        )
        key = tuple(want)
        hit = cache.get(key)
        if hit is None or now - hit[0] >= NOTES_TTL:
            if len(cache) > 200:
                cache.clear()
            hit = cache[key] = (now, stock_notes.notes_for(conn, want, now))
    return {
        "as_of": hit[0].isoformat(),
        "notes": {
            str(i): [
                {"kind": n.kind, "tone": n.tone, "text": n.text, "rank": n.rank, "detail": n.detail}
                for n in ns
            ]
            for i, ns in hit[1].items()
        },
    }


@router.get("/index-members")
def index_members(
    request: Request,
    who: CurrentUser,
    conn: WConn,
    symbol: str | None = None,
    industry: str | None = None,
) -> dict[str, Any]:
    """The stocks inside an index (`symbol`, from NSE's official list) or inside one of our industry groups (`industry`), matched to our instruments. Their prices come from
    the live quotes route; an index with no stored list (Sensex, India VIX, ...) is a 404 that says so."""
    if (symbol is None) == (industry is None):
        raise HTTPException(400, "give either symbol or industry")
    found: list[tuple[int, str, str | None]]
    if industry is not None:
        sector_of = sectors_data.sectors_on(conn, _st(request).clock.now().astimezone(IST).date())
        ids = [i for i, sec in sector_of.items() if sec == industry]
        if not ids:
            raise HTTPException(404, f"no industry {industry}")
        found = conn.execute(
            "SELECT instrument_id, symbol, name FROM instrument WHERE instrument_id = ANY(%s) ORDER BY symbol",
            (ids,),
        ).fetchall()
        return {"kind": "industry", "symbol": None, "name": industry, "as_of": None, "unmatched": 0,
                "members": [{"instrument_id": i, "symbol": s, "name": n, "industry": industry} for i, s, n in found]}  # fmt: skip
    assert symbol is not None
    lake = getattr(request.app.state, "lake", Path("data/lake"))
    listed = index_members_data.members(lake, symbol)
    if listed is None:
        raise HTTPException(404, f"no constituent list stored for {symbol}")
    as_of, rows = listed
    by_isin = {
        isin: (i, s, n)
        for i, isin, s, n in conn.execute(
            "SELECT instrument_id, isin, symbol, name FROM instrument WHERE asset_class='equity' AND isin = ANY(%s)",
            ([m.isin for m in rows],),
        )
    }
    out, unmatched = [], 0
    for m in rows:
        hit = by_isin.get(m.isin)
        if hit is None:
            unmatched += 1
            continue
        out.append(
            {
                "instrument_id": hit[0],
                "symbol": hit[1],
                "name": hit[2] or m.name,
                "industry": m.industry,
            }
        )
    return {
        "kind": "index",
        "symbol": symbol,
        "name": sectors.SECTORS.get(symbol, symbol.title()),
        "as_of": as_of.isoformat(),
        "unmatched": unmatched,
        "members": out,
    }


class WatchBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=30)


@router.get("/watchlist")
def watchlist_view(who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """The caller's watched stocks, newest first. Their score and levels come from the per-stock routes."""
    return {
        "items": [
            {"instrument_id": a, "symbol": s, "name": n, "added_at": at.isoformat(), "added_price": None if p is None else format(p.normalize(), "f")}
            for a, s, n, at, p in watchlist.items(conn, who.session.user_id)
        ]
    }  # fmt: skip


@router.post("/watchlist")
def watchlist_add(
    body: WatchBody, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    try:
        watchlist.add(conn, who.session.user_id, body.symbol, _st(request).clock.now())
    except watchlist.NoSuchStock as e:
        raise HTTPException(404, str(e)) from e
    except watchlist.WatchlistFull as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


class AlertBody(BaseModel):
    instrument_id: int
    conditions: list[dict[str, str]] = Field(min_length=1, max_length=10)


@router.get("/alerts")
def alerts_view(who: CurrentUser, conn: WConn, instrument_id: int | None = None) -> dict[str, Any]:
    """The caller's price alerts, fired ones first."""
    return {
        "alerts": [
            {
                **a,
                "alert_id": str(a["alert_id"]),
                "created_at": a["created_at"].isoformat(),
                "triggered_at": None
                if a["triggered_at"] is None
                else a["triggered_at"].isoformat(),
            }
            for a in price_alerts.list_alerts(
                conn, who.session.user_id, instrument_id=instrument_id
            )
        ]
    }


@router.post("/alerts")
def alert_add(body: AlertBody, request: Request, who: CurrentUser, conn: WConn) -> dict[str, str]:
    try:
        alert_id = price_alerts.create(
            conn,
            who.session.user_id,
            iid=body.instrument_id,
            conditions=body.conditions,
            now=_st(request).clock.now(),
        )
    except price_alerts.NoSuchStock as e:
        raise HTTPException(404, str(e)) from e
    except price_alerts.AlertError as e:
        raise HTTPException(400, str(e)) from e
    return {"alert_id": str(alert_id)}


@router.post("/alerts/{alert_id}/rearm")
def alert_rearm(alert_id: UUID, who: CurrentUser, conn: WConn) -> dict[str, bool]:
    if not price_alerts.rearm(conn, who.session.user_id, alert_id):
        raise HTTPException(404, "no such alert")
    return {"ok": True}


@router.delete("/alerts/{alert_id}")
def alert_remove(alert_id: UUID, who: CurrentUser, conn: WConn) -> dict[str, bool]:
    if not price_alerts.remove(conn, who.session.user_id, alert_id):
        raise HTTPException(404, "no such alert")
    return {"ok": True}


@router.delete("/watchlist/{instrument_id}")
def watchlist_remove(instrument_id: int, who: CurrentUser, conn: WConn) -> dict[str, bool]:
    watchlist.remove(conn, who.session.user_id, instrument_id)
    return {"ok": True}
