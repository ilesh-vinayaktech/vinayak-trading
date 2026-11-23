# ruff: noqa: E501
"""What one chart trade would have made: each BUY paired with the SELL that closes it, for a fixed number of shares (100), with entry, exit, costs and profit.

Pure: it takes the replay rows (decisions with their next-open fills) and a `cost` function that says the statutory and broker charges of one order (or None when the schedule is unknown).
Costs are the broker's charges on each side plus a flat 5 bps slippage per side (100 shares are far below any bar's volume, so no participation term). A trade still open at the end of the rows is marked at the last close, as if sold there (its exit costs are then an estimate).
The same summary is attached to the BUY and to the SELL of a trade. A BUY on the very last bar has no fill yet and gets a pending summary. UNVALIDATED research, not advice."""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

QTY = 100
SLIPPAGE_BPS = Decimal(5)
PAISA = Decimal("0.01")
Cost = Callable[[date, str, Decimal, Decimal], Decimal | None]


class Row(Protocol):
    day: date
    close: Decimal
    action: str | None
    fill_day: date | None
    fill_price: Decimal | None


def _money(x: Decimal) -> str:
    return format(x.quantize(PAISA, rounding=ROUND_HALF_UP), "f")


def _trade(buy: Row, sell: Row | None, last: Row, cost: Cost, qty: int) -> dict[str, Any]:
    base: dict[str, Any] = {"qty": qty, "status": "closed", "entry_day": None, "entry_price": None, "exit_day": None, "exit_price": None, "mark_day": None,
                            "gross": None, "charges": None, "slippage": None, "cost": None, "net": None, "return_pct": None}  # fmt: skip
    if buy.fill_price is None or buy.fill_day is None:
        return {
            **base,
            "status": "pending_entry",
        }  # decided on the last bar: it fills at the next open
    entry = buy.fill_price
    if sell is not None and sell.fill_price is not None and sell.fill_day is not None:
        exit_, exit_day, status = sell.fill_price, sell.fill_day, "closed"
    else:  # still held (or sold on the last bar, filling at the next open): marked at the last close
        exit_, exit_day, status = last.close, last.day, "open" if sell is None else "pending_exit"
    q = Decimal(qty)
    gross = (exit_ - entry) * q
    c_in, c_out = cost(buy.fill_day, "BUY", q, entry), cost(exit_day, "SELL", q, exit_)
    slip = (entry + exit_) * q * SLIPPAGE_BPS / Decimal(10_000)
    out = {**base, "status": status, "entry_day": buy.fill_day.isoformat(), "entry_price": _money(entry), "exit_day": exit_day.isoformat() if status == "closed" else None,
           "exit_price": _money(exit_), "mark_day": exit_day.isoformat() if status != "closed" else None, "gross": _money(gross), "slippage": _money(slip)}  # fmt: skip
    if c_in is not None and c_out is not None:
        total = c_in + c_out + slip
        out.update(
            charges=_money(c_in + c_out),
            cost=_money(total),
            net=_money(gross - total),
            return_pct=_money((gross - total) / (entry * q) * 100),
        )
    return out


def summarize(rows: Sequence[Row], cost: Cost, qty: int = QTY) -> list[dict[str, Any] | None]:
    """One entry per row: the trade summary for a BUY or the SELL that closes a trade, else None."""
    out: list[dict[str, Any] | None] = [None] * len(rows)
    open_at: int | None = None
    for i, r in enumerate(rows):
        if r.action == "BUY":
            open_at = i
        elif r.action == "SELL" and open_at is not None:
            out[open_at] = out[i] = _trade(rows[open_at], r, rows[-1], cost, qty)
            open_at = None
    if open_at is not None:
        out[open_at] = _trade(rows[open_at], None, rows[-1], cost, qty)
    return out


class MarkRow:
    """One session for `summarize`: the strategy's action that day (if any) and the next session's open as its fill."""

    def __init__(
        self,
        day: date,
        close: Decimal,
        action: str | None,
        fill_day: date | None,
        fill_price: Decimal | None,
    ) -> None:
        self.day, self.close, self.action, self.fill_day, self.fill_price = (
            day,
            close,
            action,
            fill_day,
            fill_price,
        )


def rows_from_marks(
    sessions: Sequence[tuple[date, Decimal, Decimal]], marks: dict[date, str]
) -> list[MarkRow]:
    """Rows for any strategy's chart marks. `sessions` are (day, open, close) in order; an action fills at the next session's open (none on the last session yet)."""
    out: list[MarkRow] = []
    for i, (day, _open, close) in enumerate(sessions):
        action = marks.get(day)
        nxt = sessions[i + 1] if action and i + 1 < len(sessions) else None
        out.append(MarkRow(day, close, action, nxt[0] if nxt else None, nxt[1] if nxt else None))
    return out


def totals(rows: Sequence[Row], summaries: Sequence[dict[str, Any] | None]) -> dict[str, Any]:
    """The whole-chart picture: how many buys and sells, and the profit or loss of the 100-share round trips (each counted once). A trade with no known cost schedule is `unpriced` and left out of the money totals."""
    trades = unique_trades(summaries)
    decided: dict[
        int, list[str | None]
    ] = {}  # the days the strategy called each trade's BUY and SELL (the fills are the next sessions), so a caller can attach its reasons
    for r, t in zip(rows, summaries, strict=True):
        if t is None:
            continue
        pair = decided.setdefault(id(t), [None, None])
        pair[0 if r.action == "BUY" else 1] = r.day.isoformat()
    started = [t for t in trades if t["status"] != "pending_entry"]
    priced = [t for t in started if t["net"] is not None]
    gross = sum((Decimal(t["gross"]) for t in started), Decimal(0))
    cost, net = (sum((Decimal(t[k]) for t in priced), Decimal(0)) for k in ("cost", "net"))
    complete = len(priced) == len(
        started
    )  # cost and net are shown only when every trade could be priced
    closed = [t for t in priced if t["status"] == "closed"]
    return {
        "qty": QTY, "buys": sum(r.action == "BUY" for r in rows), "sells": sum(r.action == "SELL" for r in rows),
        "closed": sum(t["status"] == "closed" for t in trades), "open": sum(t["status"] in ("open", "pending_exit") for t in trades),
        "pending_entry": sum(t["status"] == "pending_entry" for t in trades), "unpriced": len(started) - len(priced),
        "wins": sum(Decimal(t["net"]) > 0 for t in closed), "losses": sum(Decimal(t["net"]) <= 0 for t in closed),
        "gross": _money(gross), "cost": _money(cost) if complete else None, "net": _money(net) if complete else None,
        "trades": [{**{k: t[k] for k in ("status", "entry_day", "entry_price", "exit_day", "exit_price", "mark_day", "gross", "cost", "net", "return_pct")}, "buy_day": decided[id(t)][0], "sell_day": decided[id(t)][1]} for t in trades],
    }  # fmt: skip


def unique_trades(summaries: Sequence[dict[str, Any] | None]) -> list[dict[str, Any]]:
    """Each round trip once (its BUY and its SELL share one dict)."""
    return list({id(t): t for t in summaries if t is not None}.values())


def _ratio(x: float | None, nd: int = 2) -> str | None:
    return None if x is None else f"{x:.{nd}f}"


def _curve(
    pnl: list[Decimal],
    held: list[bool],
    capital: Decimal,
    days: list[date],
    n_trades: int,
    cost: Decimal | None,
) -> dict[str, Any]:
    """The summary numbers of one daily profit/loss series on a fixed starting capital (no reinvesting: the strategy holds QTY shares or none)."""
    eq = peak = capital
    worst, run, longest = Decimal(0), 0, 0
    for p in pnl:
        eq += p
        if eq >= peak:
            peak, run = eq, 0
        else:
            run += 1
            longest = max(longest, run)
            worst = min(worst, (eq - peak) / peak)
    total = (eq - capital) / capital
    years = (days[-1] - days[0]).days / 365.25
    cagr = (
        float((1 + total) ** Decimal(1 / years) - 1) if years >= 1 and 1 + total > 0 else None
    )  # a rate under a year is not shown: it would extrapolate wildly
    rets = [float(p / capital) for p in pnl]
    sd = statistics.stdev(rets) if len(rets) >= 20 else 0.0
    sharpe = statistics.fmean(rets) / sd * math.sqrt(252) if sd > 0 else None
    mdd = float(worst)
    return {
        "total_return_pct": _ratio(float(total) * 100), "cagr_pct": _ratio(None if cagr is None else cagr * 100), "sharpe": _ratio(sharpe),
        "max_drawdown_pct": _ratio(mdd * 100), "calmar": _ratio(cagr / abs(mdd) if cagr is not None and mdd < 0 else None),
        "longest_underwater_sessions": longest, "recovered": run == 0, "exposure_pct": _ratio(100 * sum(held) / len(held)),
        "trades_per_year": _ratio(n_trades / years if years >= 1 else None), "cost_pct_of_capital": _ratio(None if cost is None else float(cost / capital) * 100),
    }  # fmt: skip


def performance(
    sessions: Sequence[tuple[date, Decimal, Decimal]],
    trades: Sequence[dict[str, Any]],
    regimes: dict[date, str],
    qty: int = QTY,
) -> dict[str, Any] | None:
    """The strategy as a daily equity curve on this one stock, beside buy-and-hold: return, CAGR, Sharpe, drawdown, Calmar, time under water, exposure, turnover, then by calendar year and by market regime.
    Holds `qty` shares from each BUY fill to its SELL fill (an open trade to the last close), no reinvesting; each trade's whole cost (charges + slippage) is taken on its exit day. Buy-and-hold is before costs."""
    n = len(sessions)
    if n < 2:
        return None
    days, closes, q = [s[0] for s in sessions], [s[2] for s in sessions], Decimal(qty)
    at = {d: i for i, d in enumerate(days)}
    capital = q * closes[0]
    pnl, held, years_in = [Decimal(0)] * n, [False] * n, [0] * n
    cost, priced, count = Decimal(0), True, 0
    for t in trades:
        if t["status"] == "pending_entry" or t["entry_day"] is None:
            continue
        closed = t["status"] == "closed"
        e, x = (
            at.get(date.fromisoformat(t["entry_day"])),
            at.get(date.fromisoformat(t["exit_day"] if closed else t["mark_day"])),
        )
        if e is None or x is None or x < e:
            continue
        entry, exit_ = Decimal(t["entry_price"]), Decimal(t["exit_price"])
        count += 1
        years_in[e] += 1
        for i in range(e, x + 1):
            pnl[i] += (
                (exit_ - closes[i - 1]) * q
                if closed and i == x
                else (closes[i] - entry) * q
                if i == e
                else (closes[i] - closes[i - 1]) * q
            )
            held[i] = held[i] or i < x or not closed
        if t["cost"] is None:
            priced = False
        else:
            pnl[x] -= Decimal(t["cost"])
            cost += Decimal(t["cost"])
    hold = [Decimal(0)] + [(closes[i] - closes[i - 1]) * q for i in range(1, n)]
    by_year: dict[int, dict[str, Any]] = {}
    by_regime: dict[str, dict[str, Any]] = {}
    for i, d in enumerate(days):
        y = by_year.setdefault(d.year, {"net": Decimal(0), "hold": Decimal(0), "trades": 0})
        y["net"] += pnl[i]
        y["hold"] += hold[i]
        y["trades"] += years_in[i]
        r = by_regime.setdefault(
            regimes.get(d, "UNKNOWN"),
            {"sessions": 0, "held": 0, "net": Decimal(0), "hold": Decimal(0)},
        )
        r["sessions"] += 1
        r["held"] += held[i]
        r["net"] += pnl[i]
        r["hold"] += hold[i]
    return {
        "capital": _money(capital), "sessions": n, "costs_included": priced,
        "strategy": _curve(pnl, held, capital, days, count, cost if priced else None),
        "buy_hold": _curve(hold, [True] * n, capital, days, 1, None),
        "by_year": [{"year": y, "trades": v["trades"], "net": _money(v["net"]), "return_pct": _money(v["net"] / capital * 100), "buy_hold_return_pct": _money(v["hold"] / capital * 100)} for y, v in sorted(by_year.items())],
        "by_regime": [{"regime": k, "sessions": v["sessions"], "days_held": v["held"], "net": _money(v["net"]), "buy_hold_net": _money(v["hold"])} for k, v in sorted(by_regime.items())],
    }  # fmt: skip
