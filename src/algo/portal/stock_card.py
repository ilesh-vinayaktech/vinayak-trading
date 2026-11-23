# ruff: noqa: E501
"""One stock as a short text card for a decision: price now, trend, activity, value, quality, growth, who holds it, the platform's own
view (swing score, rise odds, hold signal), what is coming up and the latest news. Everything is read from what the platform already
stores (the screener snapshot, the live feed, the models' tables); a field that is missing is simply left out. Built for a chat
message, so it stays under Telegram's 4,096 characters. Fundamentals are as filed and rankings are not forecasts: the card says so."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import psycopg

from algo.live import market_calendar

NEWS_DAYS, NEWS_ITEMS, EVENT_ITEMS, TITLE_CHARS = 7, 3, 3, 100


def _num(row: dict[str, Any], key: str) -> float | None:
    v = row.get(key)
    return None if v is None or v == "" else float(v)


def _line(label: str, parts: list[str], end: str = ".") -> str | None:
    return f"{label}: {', '.join(parts)}{end}" if parts else None


def _price(
    conn: psycopg.Connection, iid: int, sym: str, snap: dict[str, Any], as_of: date | None
) -> str | None:
    q = conn.execute(
        "SELECT ltp, prev_close, day_high, day_low, updated_at FROM live_quote WHERE instrument_id=%s",
        (iid,),
    ).fetchone()
    if q:
        ltp, prev, high, low, at = q
        change = f" ({ltp / prev - 1:+.1%} vs previous close {prev:,.2f})" if prev else ""
        span = f" Day range {low:,.2f} to {high:,.2f}." if high and low else ""
        return f"{sym}: {ltp:,.2f}{change}.{span} At {at.astimezone(market_calendar.IST):%d %b %H:%M} IST."
    bar = conn.execute(
        "SELECT close, ts FROM bar_1d WHERE instrument_id=%s ORDER BY ts DESC LIMIT 1", (iid,)
    ).fetchone()
    if bar:
        return f"{sym}: {bar[0]:,.2f} (close of {bar[1].astimezone(market_calendar.IST):%d %b})."
    price = _num(snap, "price")
    return (
        f"{sym}: {price:,.2f} (screener close of {as_of:%d %b})."
        if price is not None and as_of
        else None
    )


def _age(now: datetime, t: datetime) -> str:
    days = (now - t).days
    return "today" if days < 1 else f"{days}d ago"


def card(conn: psycopg.Connection, symbol: str, now: datetime) -> str:
    sym = symbol.upper()
    inst = conn.execute(
        "SELECT instrument_id FROM instrument WHERE symbol=%s ORDER BY (status='active') DESC, instrument_id LIMIT 1",
        (sym,),
    ).fetchone()
    if inst is None:
        return f"No instrument {sym}."
    iid = inst[0]
    snap_row = conn.execute(
        "SELECT as_of, row FROM screener_snapshot WHERE instrument_id=%s ORDER BY as_of DESC LIMIT 1",
        (iid,),
    ).fetchone()
    as_of, snap = (snap_row[0], dict(snap_row[1])) if snap_row else (None, {})
    price = _price(conn, iid, sym, snap, as_of)
    if price is None:
        return f"{sym}: No price yet."

    def n(key: str) -> float | None:
        return _num(snap, key)

    out: list[str | None] = []
    if snap.get("name"):
        out.append(f"{sym} - {snap['name']}")
        facts = (
            snap.get("sector"),
            f"{snap['segment']} cap" if snap.get("segment") else None,
            f"market cap Rs {n('market_cap'):,.0f} cr" if n("market_cap") is not None else None,
        )
        out.append(" | ".join(f for f in facts if f) or None)
    out.append(price)
    returns = (
        ("1w", "chg_1w"),
        ("1m", "chg_1m"),
        ("3m", "chg_3m"),
        ("6m", "chg_6m"),
        ("1y", "chg_1y"),
    )
    out.append(
        _line("Returns", [f"{k} {v:+.1f}%" for k, key in returns if (v := n(key)) is not None])
    )
    hi, lo = n("pct_from_52w_high"), n("pct_from_52w_low")
    out.append(
        _line(
            "52 weeks",
            [
                p
                for p in (
                    f"{abs(hi):.0f}% below the high" if hi is not None else "",
                    f"{lo:.0f}% above the low" if lo is not None else "",
                )
                if p
            ],
        )
    )
    # trend: strength, where the price sits against its averages, and the 50/200-day order
    moves = [
        f"{abs(v):.1f}% {'above' if v >= 0 else 'below'} the {name}"
        for name, key in (("50-day average", "price_vs_sma50"), ("200-day", "price_vs_sma200"))
        if (v := n(key)) is not None
    ]
    cross = n("sma50_vs_sma200")
    strength = [
        p
        for p in (
            f"RSI {n('rsi_14'):.0f}" if n("rsi_14") is not None else "",
            f"ADX {n('adx_14'):.0f}" if n("adx_14") is not None else "",
        )
        if p
    ]
    groups = [
        ", ".join(strength),
        ", ".join(moves),
        "" if cross is None else f"the 50-day is {'above' if cross >= 0 else 'below'} the 200-day",
    ]
    out.append(f"Trend: {'; '.join(g for g in groups if g)}." if any(groups) else None)
    delivery = ""
    if n("delivery_pct") is not None:
        delivery = f"delivery {n('delivery_pct'):.0f}%" + (
            f" ({n('delivery_vs_avg'):.1f}x its 20-day average)"
            if n("delivery_vs_avg") is not None
            else ""
        )
    activity = (
        f"volume {n('volume_ratio'):.1f}x its average" if n("volume_ratio") is not None else "",
        delivery,
        f"turnover Rs {n('turnover_cr'):,.0f} cr" if n("turnover_cr") is not None else "",
    )
    out.append(_line("Activity", [p for p in activity if p]))
    pe = ""
    if n("pe") is not None:
        pe = f"P/E {n('pe'):.1f}" + (
            f" (sector median {n('pe_sector_median'):.1f})"
            if n("pe_sector_median") is not None
            else ""
        )
    value = (
        pe,
        f"P/B {n('pb'):.1f}" if n("pb") is not None else "",
        f"EV/EBITDA {n('ev_ebitda'):.1f}" if n("ev_ebitda") is not None else "",
        f"dividend yield {n('dividend_yield'):.1f}%" if n("dividend_yield") is not None else "",
    )
    out.append(_line("Value", [p for p in value if p]))
    quality = (
        ("ROE", "roe", "{:.1f}%"),
        ("ROCE", "roce", "{:.1f}%"),
        ("operating margin", "operating_margin", "{:.1f}%"),
        ("net margin", "net_margin", "{:.1f}%"),
        ("debt/equity", "debt_to_equity", "{:.2f}"),
        ("interest cover", "interest_coverage", "{:.1f}x"),
        ("current ratio", "current_ratio", "{:.2f}"),
    )
    out.append(
        _line(
            "Quality",
            [
                f"{label} {fmt.format(v)}"
                for label, key, fmt in quality
                if (v := n(key)) is not None
            ],
        )
    )
    period = snap.get("latest_period")
    when = f"{date.fromisoformat(period):%b %Y}, " if period else ""
    growth = (("revenue", "revenue_growth"), ("profit", "profit_growth"), ("EPS", "eps_growth"))
    out.append(
        _line(
            f"Growth ({when}year on year)",
            [f"{label} {v:+.1f}%" for label, key in growth if (v := n(key)) is not None],
        )
    )
    holders = []
    for label, pct_key, chg_key in (
        ("promoter", "promoter_pct", "promoter_change"),
        ("FII", "fii_pct", "fii_change"),
        ("DII", "dii_pct", "dii_change"),
        ("mutual funds", "mf_pct", "mf_change"),
    ):
        if (p := n(pct_key)) is not None:
            holders.append(
                f"{label} {p:.1f}%" + (f" ({c:+.2f})" if (c := n(chg_key)) is not None else "")
            )
    out.append(_line("Holding", holders))
    if n("score") is not None:
        out.append(
            f"Swing score {n('score'):.1f}/100"
            + (f" ({snap['setup']})" if snap.get("setup") else "")
            + (f": {snap['score_why']}" if snap.get("score_why") else "")
            + "."
        )
    odds = conn.execute(
        "SELECT day, prob, pct FROM rise_odds WHERE instrument_id=%s AND kind='rel' AND horizon=5 ORDER BY day DESC LIMIT 1",
        (iid,),
    ).fetchone()
    if odds:
        out.append(
            f"Rise odds (beat the market in 5 days): {odds[1]:.0%}, ahead of {odds[2]:.0f}% of stocks ({odds[0]:%d %b})."
        )
    hold = conn.execute(
        "SELECT action, rank_pct, entry_day FROM hold_signal WHERE instrument_id=%s ORDER BY day DESC LIMIT 1",
        (iid,),
    ).fetchone()
    if hold:
        call = {"BUY": "BUY today", "SELL": "SELL today", "HOLD": "HOLD", "NONE": "no call"}.get(
            hold[0], hold[0]
        )
        out.append(
            f"Hold signal: {call}, rank {hold[1]:.0f} of 100"
            + (f", bought {hold[2]:%d %b}" if hold[0] == "HOLD" and hold[2] else "")
            + "."
        )
    today = now.astimezone(market_calendar.IST).date()
    events = [
        f"{ex:%d %b} {kind}"
        + (f" Rs {amount:.2f}" if amount else f" ({subject})" if subject else "")
        for ex, kind, amount, subject in conn.execute(
            "SELECT ex_date, kind, amount, subject FROM corporate_action_upcoming WHERE instrument_id=%s AND ex_date >= %s ORDER BY ex_date LIMIT %s",
            (iid, today, EVENT_ITEMS),
        ).fetchall()
    ]
    out.append(_line("Coming up", ["; ".join(events)] if events else []))
    news = conn.execute(
        "SELECT title, source, published_at, coalesce(laya_sentiment, sentiment) FROM news_item WHERE %s = ANY(symbols) AND published_at > %s - make_interval(days => %s)"
        " AND published_at <= %s ORDER BY published_at DESC LIMIT %s",
        (sym, now, NEWS_DAYS, now, NEWS_ITEMS),
    ).fetchall()
    if news:
        out.append("News:")
        for title, source, at, s in news:
            mark = "•" if s is None or abs(s) < 0.2 else "▲" if s > 0 else "▼"
            t = title if len(title) <= TITLE_CHARS else title[: TITLE_CHARS - 1] + "…"
            out.append(f"{mark} {t} ({source}, {_age(now, at)})")
    if snap:
        filed = (
            f"Fundamentals as filed for {date.fromisoformat(period):%b %Y}; screener"
            if period
            else "Screener"
        )
        out.append(f"{filed} as of {as_of:%d %b}. Scores and odds are rankings, not forecasts.")
    text = "\n".join(line for line in out if line)
    return text if len(text) <= 4000 else text[:3999] + "…"
