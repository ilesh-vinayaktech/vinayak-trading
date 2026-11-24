# ruff: noqa: E501
"""A manual buy with exit rules. The owner buys a stock by hand and lists conditions under which to be asked to sell it; the buy is an
ordinary order (the click is its approval, so the risk checks and the OMS still apply). `check` runs every few minutes in market hours: once
the buy has filled it reads the live price, the previous session's bar and the daily indicators, and when ANY condition holds it proposes ONE
sell order for exactly this trade's shares, PENDING, for the owner to approve or reject (portal and Telegram). Nothing is sold unasked, and
shares bought by hand elsewhere or by a strategy are never part of it. A "no" (or an unanswered order) is not asked again before the next day.

A condition is `{"left": A, "op": "<" | "<=" | ">" | ">=", "right": B}` where an operand is one of
  price (the live price)  prev_low / prev_high / prev_close (the last finished session)  entry[:pct] (the buy's fill, moved by pct %, e.g. entry:-5)
  a number  or  an indicator `name:args[@output]` from the chart catalogue (rsi:14, ema:20, macd@signal), computed on the daily bars through
  yesterday plus today's bar so far (open/high/low from the exchange, close = the live price).
A price older than 15 minutes (no live feed) decides nothing. UNVALIDATED research: nothing here places a real order by itself."""

from __future__ import annotations

import operator
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from algo.data.store.instruments import InstrumentRepo, NotFoundError
from algo.indicators.catalog import Bars, IndicatorError, compute, parse_spec
from algo.live.market_calendar import windows_for
from algo.paper import book, orders

IST = ZoneInfo("Asia/Kolkata")
OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
LEVELS = ("prev_low", "prev_high", "prev_close")
MAX_CONDITIONS = 10
STALE = timedelta(minutes=15)  # a live price older than this is not a price to decide a sale on
HISTORY_DAYS = 600  # calendar days of daily bars read for the indicators
ACTIVE = ("WAITING", "OPEN", "TRIGGERED")
Operand = tuple[Any, ...]


class ManualError(ValueError):
    pass


def _number(s: str) -> Decimal | None:
    try:
        v = Decimal(s)
    except ArithmeticError:
        return None
    return v if v.is_finite() else None


def parse_operand(text: str) -> Operand:
    s = str(text).strip().lower()
    if s == "price" or s in LEVELS:
        return (s,)
    if s == "entry" or s.startswith("entry:"):
        pct = _number(s[6:] or "0")
        if pct is None or not -100 < pct < 1000:
            raise ManualError(
                f"{text!r}: entry needs a percentage between -100 and 1000, like entry:-5"
            )
        return ("entry", pct)
    n = _number(s)
    if n is not None:
        return ("num", n)
    name, _, out = s.partition("@")
    try:
        ind, _ = parse_spec(name)
    except IndicatorError as e:
        raise ManualError(f"{text!r}: {e}") from None
    keys = [o.key for o in ind.outputs]
    out = out or keys[0]
    if out not in keys:
        raise ManualError(f"{text!r}: {ind.name} has outputs {', '.join(keys)}")
    return ("ind", name, out)


def validate(conditions: Any) -> list[dict[str, str]]:
    """The conditions as stored (operands trimmed and lower-cased), or a ManualError saying what is wrong."""
    if not isinstance(conditions, list) or not 1 <= len(conditions) <= MAX_CONDITIONS:
        raise ManualError(f"give between 1 and {MAX_CONDITIONS} exit conditions")
    out = []
    for c in conditions:
        if not isinstance(c, dict) or c.get("op") not in OPS or not {"left", "right"} <= c.keys():
            raise ManualError("a condition is {left, op, right} with op one of < <= > >=")
        left, right = parse_operand(c["left"]), parse_operand(c["right"])
        if left[0] == right[0] == "num":
            raise ManualError("a condition needs something that moves (price, an indicator...)")
        out.append(
            {
                "left": str(c["left"]).strip().lower(),
                "op": c["op"],
                "right": str(c["right"]).strip().lower(),
            }
        )
    return out


@dataclass
class Snapshot:
    price: Decimal
    prev: dict[str, Decimal] | None  # low / high / close of the last finished session
    bars: Bars  # daily bars through yesterday, then today's so far


def snapshot(conn: psycopg.Connection, iid: int, now: datetime) -> Snapshot | None:
    """The live price with the daily history, or None when there is no fresh price."""
    q = conn.execute(
        "SELECT ltp, day_open, day_high, day_low, volume, updated_at FROM live_quote WHERE instrument_id=%s",
        (iid,),
    ).fetchone()
    if q is None or now - q[5] > STALE:
        return None
    ltp, d_open, d_high, d_low, vol, _ = q
    today_start = datetime.combine(now.astimezone(IST).date(), time(0), IST)
    rows = conn.execute(
        "SELECT DISTINCT ON (d) open, high, low, close, volume FROM ("
        " SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date d, open, high, low, close, volume, source, dataset_version FROM bar_1d"
        " WHERE instrument_id=%s AND ts >= %s AND ts < %s) t ORDER BY d, (source='kite') DESC, dataset_version DESC",
        (iid, today_start - timedelta(days=HISTORY_DAYS), today_start),
    ).fetchall()
    o, h, lo, c, v = ([Decimal(r[i]) for r in rows] for i in range(5))
    prev = {"low": lo[-1], "high": h[-1], "close": c[-1]} if rows else None
    o.append(d_open if d_open is not None else ltp)
    h.append(max(d_high if d_high is not None else ltp, ltp))
    lo.append(min(d_low if d_low is not None else ltp, ltp))
    c.append(ltp)
    v.append(Decimal(vol or 0))
    return Snapshot(ltp, prev, Bars(o, h, lo, c, v))


def value(op: Operand, snap: Snapshot, entry: Decimal | None) -> Decimal | None:
    kind = op[0]
    if kind == "price":
        return snap.price
    if kind == "num":
        return Decimal(op[1])
    if kind == "entry":
        return None if entry is None else entry * (1 + op[1] / 100)
    if kind == "ind":
        _, _, series = compute(op[1], snap.bars)
        return series[op[2]][-1]
    return None if snap.prev is None else snap.prev[kind[5:]]  # prev_low -> low


def first_true(
    conditions: list[dict[str, str]], snap: Snapshot, entry: Decimal | None
) -> str | None:
    """The first condition that holds, said with its numbers; None when none does (a condition that cannot be worked out yet does not hold)."""
    for c in conditions:
        a, b = (
            value(parse_operand(c["left"]), snap, entry),
            value(parse_operand(c["right"]), snap, entry),
        )
        if a is not None and b is not None and OPS[c["op"]](a, b):
            return f"{c['left']} {a:.2f} {c['op']} {c['right']} {b:.2f}"
    return None


def _session(conn: psycopg.Connection, now: datetime) -> tuple[datetime, datetime]:
    """(earliest fill, expiry) of an order made now: the session in progress, else the next one."""
    today = now.astimezone(IST).date()
    for k in range(8):
        for start, end in windows_for(conn, today + timedelta(days=k)):
            if end > now:
                return max(start, now), end
    return now, now + timedelta(days=4)


def _ref_price(conn: psycopg.Connection, iid: int) -> Decimal:
    row = conn.execute(
        "SELECT coalesce((SELECT ltp FROM live_quote WHERE instrument_id=%s),"
        " (SELECT close FROM bar_1d WHERE instrument_id=%s ORDER BY ts DESC, dataset_version DESC LIMIT 1))",
        (iid, iid),
    ).fetchone()
    if row is None or row[0] is None:
        raise ManualError("no price is known for this stock")
    return Decimal(row[0])


def _insert_order(
    conn: psycopg.Connection,
    user_id: UUID,
    iid: int,
    side: str,
    qty: Decimal,
    ref: Decimal,
    reason: str,
    now: datetime,
) -> UUID:
    not_before, expires = _session(conn, now)
    row = conn.execute(
        "INSERT INTO paper_order (user_id, decision_day, instrument_id, side, qty, ref_price, reason, created_at, not_before, expires_at)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING order_id",
        (
            user_id,
            now.astimezone(IST).date(),
            iid,
            side,
            qty,
            ref,
            reason[:200],
            now,
            not_before,
            expires,
        ),
    ).fetchone()
    assert row is not None
    return UUID(str(row[0]))


def create(
    conn: psycopg.Connection,
    user_id: UUID,
    *,
    iid: int,
    qty: Decimal,
    conditions: Any,
    now: datetime,
    order_type: str = "MARKET",
    limit_price: Decimal | None = None,
) -> UUID:
    """Buy `qty` now (approved by this call) and watch it. Raises ManualError (conditions, quantity) or orders.OrderError (the order itself was refused)."""
    conds = validate(conditions)
    try:
        step = InstrumentRepo(conn).terms_as_of(iid, now.astimezone(IST).date()).qty_step
    except NotFoundError:
        step = Decimal(1)
    if qty <= 0 or qty % step:
        raise ManualError(f"the quantity must be a positive multiple of {step}")
    oid = _insert_order(conn, user_id, iid, "BUY", qty, _ref_price(conn, iid), "manual buy", now)
    try:
        orders.approve(
            conn, oid, user_id=user_id, now=now, order_type=order_type, limit_price=limit_price
        )
    except orders.OrderError:
        try:
            orders.reject(
                conn, oid, user_id=user_id, now=now, reason="other", note="manual buy refused"
            )
        except orders.OrderError:
            pass  # the OMS had already closed it
        raise
    row = conn.execute(
        "INSERT INTO manual_trade (user_id, instrument_id, qty, conditions, entry_order_id, created_at) VALUES (%s,%s,%s,%s,%s,%s) RETURNING trade_id",
        (user_id, iid, qty, Jsonb(conds), oid, now),
    ).fetchone()
    assert row is not None
    return UUID(str(row[0]))


def cancel(conn: psycopg.Connection, user_id: UUID, trade_id: UUID, now: datetime) -> None:
    """Stop watching a filled trade (the shares stay in the account). A sale already proposed for it is withdrawn."""
    row = conn.execute(
        "SELECT status, exit_order_id FROM manual_trade WHERE trade_id=%s AND user_id=%s FOR UPDATE",
        (trade_id, user_id),
    ).fetchone()
    if row is None:
        raise ManualError("no such trade")
    if row[0] not in ("OPEN", "TRIGGERED"):
        raise ManualError(
            "the buy has not filled yet; cancel once it has"
            if row[0] == "WAITING"
            else f"this trade is {row[0].lower()}"
        )
    if row[0] == "TRIGGERED":
        try:
            orders.reject(conn, row[1], user_id=user_id, now=now, reason="changed_mind")
        except orders.OrderError:
            pass  # already answered
    conn.execute(
        "UPDATE manual_trade SET status='CANCELLED', closed_at=%s WHERE trade_id=%s",
        (now, trade_id),
    )


def watched(conn: psycopg.Connection, user_id: UUID) -> set[int]:
    """The stocks with an active manual trade: the daily strategy does not propose selling those (their exit is the owner's rule)."""
    return {
        r[0]
        for r in conn.execute(
            "SELECT instrument_id FROM manual_trade WHERE user_id=%s AND status = ANY(%s)",
            (user_id, list(ACTIVE)),
        )
    }


KEYS = (
    "trade_id",
    "symbol",
    "instrument_id",
    "qty",
    "conditions",
    "status",
    "entry_price",
    "trigger_detail",
    "created_at",
    "closed_at",
    "entry_status",
    "exit_status",
    "exit_order_id",
    "snooze_until",
)


def list_trades(
    conn: psycopg.Connection, user_id: UUID, *, instrument_id: int | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT t.trade_id, i.symbol, t.instrument_id, t.qty, t.conditions, t.status, t.entry_price, t.trigger_detail, t.created_at, t.closed_at,"
        " eo.status, xo.status, t.exit_order_id, t.snooze_until"
        " FROM manual_trade t JOIN instrument i USING (instrument_id) JOIN paper_order eo ON eo.order_id = t.entry_order_id LEFT JOIN paper_order xo ON xo.order_id = t.exit_order_id"
        " WHERE t.user_id=%s AND (%s::bigint IS NULL OR t.instrument_id=%s) ORDER BY t.created_at DESC LIMIT %s",
        (user_id, instrument_id, instrument_id, limit),
    ).fetchall()
    return [dict(zip(KEYS, r, strict=True)) for r in rows]


def _next_day(now: datetime) -> datetime:
    return datetime.combine(
        now.astimezone(IST).date() + timedelta(days=1), time(0), IST
    ).astimezone(UTC)


def _set(conn: psycopg.Connection, trade_id: UUID, **cols: Any) -> None:
    conn.execute(
        f"UPDATE manual_trade SET {', '.join(f'{k}=%s' for k in cols)} WHERE trade_id=%s",
        (*cols.values(), trade_id),
    )  # noqa: S608 - column names are this module's own


def check(conn: psycopg.Connection, now: datetime) -> int:
    """Move every active trade one step (buy filled -> watching -> sale proposed -> closed). Returns how many sales were proposed this time. Safe to repeat."""
    proposed = 0
    for tid, user_id, iid, qty, conds, status, entry_oid, entry, exit_oid, snooze in conn.execute(
        "SELECT trade_id, user_id, instrument_id, qty, conditions, status, entry_order_id, entry_price, exit_order_id, snooze_until"
        " FROM manual_trade WHERE status = ANY(%s) ORDER BY created_at",
        (list(ACTIVE),),
    ).fetchall():
        if status == "WAITING":
            st = conn.execute(
                "SELECT status, fill_price FROM paper_order WHERE order_id=%s", (entry_oid,)
            ).fetchone()
            assert st is not None
            if st[0] in ("REJECTED", "EXPIRED", "FAILED"):
                _set(
                    conn,
                    tid,
                    status="CANCELLED",
                    closed_at=now,
                    trigger_detail=f"the buy was {st[0].lower()}",
                )
                continue
            if st[0] != "FILLED":
                continue
            entry, status = st[1], "OPEN"
            _set(conn, tid, status=status, entry_price=entry)
        if status == "TRIGGERED":
            st = conn.execute(
                "SELECT status FROM paper_order WHERE order_id=%s", (exit_oid,)
            ).fetchone()
            assert st is not None
            if st[0] == "FILLED":
                _set(conn, tid, status="CLOSED", closed_at=now)
            elif st[0] in (
                "REJECTED",
                "EXPIRED",
                "FAILED",
            ):  # not sold: watch again, but ask no more today
                _set(conn, tid, status="OPEN", snooze_until=_next_day(now))
            continue
        if snooze is not None and now < snooze:
            continue
        held = book.load(conn, user_id).quantities().get(iid, Decimal(0))
        sell = min(qty, held)
        if sell <= 0:
            _set(
                conn,
                tid,
                status="CANCELLED",
                closed_at=now,
                trigger_detail="the shares are no longer held",
            )
            continue
        snap = snapshot(conn, iid, now)
        why = None if snap is None else first_true(conds, snap, entry)
        if snap is None or why is None:
            continue
        oid = _insert_order(
            conn, user_id, iid, "SELL", sell, snap.price, f"manual exit: {why}", now
        )
        _set(conn, tid, status="TRIGGERED", exit_order_id=oid, trigger_detail=why)
        proposed += 1
    return proposed
