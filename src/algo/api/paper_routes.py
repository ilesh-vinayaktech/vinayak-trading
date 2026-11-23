# ruff: noqa: E501
"""Paper trading for the signed-in user: their account and settings, what it holds, the orders waiting for their answer.

Every route acts on the caller's own account (no user id in any path), so nobody can reach anyone else's; an order id that
is not theirs looks like it does not exist. Money and quantities leave as decimal STRINGS (never floats) and are only ever
formatted by the browser. UNVALIDATED research: nothing here can place a real order."""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Literal, get_args
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from algo.api.security import CurrentUser, PortalSettings, WConn
from algo.data import sectors as sectors_data
from algo.data.corporate_actions import upcoming_within
from algo.execution import live_gate, regulatory
from algo.live import heartbeat
from algo.live.market_calendar import IST
from algo.paper import book, definitions, journal, orders
from algo.paper.universe import UNIVERSES
from algo.portal import audit, kite_vault
from algo.portfolio import risk_view
from algo.strategies.breakout_ride import BreakoutRideParams
from algo.strategies.rise_tilt import RiseTiltParams
from algo.strategies.trend_pullback import TrendPullbackParams
from algo.strategies.trend_ride import TrendRideParams
from algo.strategy import stage

router = APIRouter(prefix="/api/paper", tags=["paper"])
TIMEFRAMES = (("1D", "Daily", True), ("1h", "1 hour", False), ("15m", "15 minutes", False))
STATUSES = {"PENDING", "APPROVED", "REJECTED", "EXPIRED", "FILLED", "FAILED"}
WARN_DAYS = 10  # an announced action this close is worth a look before an order is approved
OPEN = ("PENDING", "APPROVED")  # an order still to be decided or filled


def _heads_up(request: Request, conn: Any, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Announced actions coming within WARN_DAYS for these instruments, ready to send."""
    today = _st(request).clock.now().astimezone(IST).date()
    return {
        iid: [
            {**u, "ex_date": u["ex_date"].isoformat(), "num": _opt(u["num"]), "den": _opt(u["den"]), "amount": _opt(u["amount"])}
            for u in items
        ]
        for iid, items in upcoming_within(conn, ids, today, WARN_DAYS).items()
    }  # fmt: skip


class CreateBody(BaseModel):
    initial_cash: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    universe: str = Field(default="nifty200", max_length=20)
    max_instruments: int | None = Field(default=None, ge=5, le=500)
    timeframe: str = Field(default="1D", max_length=5)
    params: dict[str, int] = Field(default_factory=dict)
    mode: Venue = (
        "paper"  # live: the capital is the money the platform may use, never the whole Kite account
    )


class SettingsBody(BaseModel):
    enabled: bool | None = None
    universe: str | None = Field(default=None, max_length=20)
    max_instruments: int | None = Field(
        default=None, ge=5, le=500
    )  # an explicit null clears the cap
    timeframe: str | None = Field(default=None, max_length=5)
    params: dict[str, int] | None = None


def _s(d: Decimal) -> str:
    return format(
        d.normalize(), "f"
    )  # no scientific notation (20000 / 100 is Decimal('2E+2')) and no trailing zeros


def _opt(d: Decimal | None) -> str | None:
    return None if d is None else _s(d)


def _st(request: Request) -> PortalSettings:
    st: PortalSettings = request.app.state.portal
    return st


PARAMS_BY_KIND: dict[str, Any] = {
    "trend_pullback": TrendPullbackParams,
    "trend_ride": TrendRideParams,
    "breakout_ride": BreakoutRideParams,
    "rise_tilt": RiseTiltParams,
}


def _params(overrides: dict[str, int], kind: str = "trend_pullback") -> dict[str, int]:
    cls = PARAMS_BY_KIND[kind]
    try:
        return cls(**{**cls().model_dump(), **overrides}).model_dump()  # type: ignore[no-any-return]
    except ValidationError as e:
        why = "; ".join(f"{'.'.join(map(str, x['loc']))} {x['msg']}" for x in e.errors())
        raise HTTPException(400, f"those strategy settings are not allowed: {why}") from e


def _options() -> dict[str, Any]:
    return {
        "universes": [{"key": k, "label": label} for k, (label, _) in UNIVERSES.items()],
        "timeframes": [{"key": k, "label": label, "available": ok} for k, label, ok in TIMEFRAMES],
        "params": {
            name: list(get_args(f.annotation))
            for name, f in TrendPullbackParams.model_fields.items()
        },
        "ride_params": {
            name: list(get_args(f.annotation)) for name, f in TrendRideParams.model_fields.items()
        },
        "breakout_params": {
            name: list(get_args(f.annotation))
            for name, f in BreakoutRideParams.model_fields.items()
        },
    }


Venue = Literal["paper", "live"]


def _key(who: CurrentUser, mode: Venue = "paper") -> UUID:
    """The account key of the caller's paper or live account (a person can run one of each)."""
    return book.account_key(who.session.user_id, mode.upper())


def _own(conn: Any, who: CurrentUser, mode: Venue = "paper") -> dict[str, Any]:
    acct = book.get_account(conn, _key(who, mode))
    if acct is None:
        raise HTTPException(404, f"no {mode} account yet")
    return acct


@router.get("/account")
def account(who: CurrentUser, conn: WConn, mode: Venue = "paper") -> dict[str, Any]:
    acct = book.get_account(conn, _key(who, mode))
    shown = None
    if acct is not None:
        shown = {
            "strategy_id": acct["strategy_id"], "enabled": acct["enabled"], "mode": acct["mode"], "initial_cash": _s(acct["initial_cash"]),
            "started_on": acct["started_on"].isoformat(), "attention": acct["attention"], "universe": acct["universe"],
            "max_instruments": acct["max_instruments"], "timeframe": acct["timeframe"], "params": acct["params"], "screen": acct["screen"],
            "definition": acct["definition"]["name"] if acct["definition"] else None,
            "config_id": None if acct["config_id"] is None else str(acct["config_id"]),  # the saved strategy this account runs
        }  # fmt: skip
    return {"label": "UNVALIDATED", "options": _options(), "account": shown}


@router.post("/account")
def create_account(
    body: CreateBody, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    now = _st(request).clock.now()
    params = _params(body.params)
    try:
        book.create_account(
            conn,
            who.session.user_id,
            mode=body.mode.upper(),
            strategy_id="trend_pullback",
            params=params,
            initial_cash=body.initial_cash,
            started_on=now.astimezone(IST).date(),
            now=now,
            universe=body.universe,
            max_instruments=body.max_instruments,
            timeframe=body.timeframe,
        )
    except book.PaperError as e:
        raise HTTPException(400, str(e)) from e
    audit.record(
        conn,
        now=now,
        action="paper.account_created",
        actor_user_id=who.session.user_id,
        target_type="paper_account",
        target_id=str(_key(who, body.mode)),
        detail={
            "mode": body.mode,
            "universe": body.universe,
            "max_instruments": body.max_instruments,
            "timeframe": body.timeframe,
            "initial_cash": _s(body.initial_cash),
        },
    )
    return {"ok": True}


@router.get("/live-status")
def live_status(request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Whether live trading can run for this person right now, and why not when it cannot: the same gate the live process refuses to start without
    (ALGO_LIVE, the strategy in the LIVE stage, a valid Kite session, regulatory rules recorded and fresh) and whether that process is alive."""
    st, now = _st(request), _st(request).clock.now()
    acct = book.get_account(conn, _key(who, "live"))
    config_id = None if acct is None else acct["config_id"]
    strategy_stage = "RESEARCH" if config_id is None else stage.current(conn, config_id)
    session = kite_vault.user_credentials(conn, st.ring, user_id=who.session.user_id, now=now)
    problems = live_gate.problems(
        os.environ, strategy_stage, session is not None, regulatory.check(conn, now.date())
    )
    if acct is not None and config_id is None:
        problems.append("the live account has no strategy yet")
    beat = heartbeat.load(conn).get("live")
    silent = None if beat is None else int((now - beat.beat_at).total_seconds())
    return {
        "account": acct is not None,
        "open": acct is not None and not problems,
        "problems": problems,
        "stage": strategy_stage,
        "process": None if beat is None else {"state": beat.state, "silent_s": silent, "detail": beat.detail},
    }  # fmt: skip


@router.get("/definitions")
def definition_candidates(who: CurrentUser, conn: WConn) -> dict[str, Any]:
    """Strategy definitions whose study passed its development verdict, and how far each is from paper trading: only the ones that passed the global holdout can be started."""
    return {"label": "UNVALIDATED", "definitions": definitions.candidates(conn)}


@router.post("/definitions/{experiment_id}/start")
def start_definition(
    experiment_id: int, request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, bool]:
    _own(conn, who, mode)
    try:
        name = definitions.start(conn, _key(who, mode), experiment_id)
    except book.PaperError as e:
        raise HTTPException(400, str(e)) from e
    audit.record(
        conn,
        now=_st(request).clock.now(),
        action="paper.definition_started",
        actor_user_id=who.session.user_id,
        target_type="paper_account",
        target_id=str(_key(who, mode)),
        detail={"experiment_id": experiment_id, "name": name},
    )
    return {"ok": True}


@router.post("/account/settings")
def change_settings(
    body: SettingsBody, request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, bool]:
    acct = _own(conn, who, mode)
    changes: dict[str, Any] = {}
    if body.universe is not None:
        changes["universe"] = body.universe
    if "max_instruments" in body.model_fields_set:
        changes["max_instruments"] = body.max_instruments
    if body.timeframe is not None:
        changes["timeframe"] = body.timeframe
    if body.params is not None:
        changes["params"] = _params(
            {**acct["params"], **body.params},
            acct["strategy_id"] if acct["strategy_id"] in PARAMS_BY_KIND else "trend_pullback",
        )
    try:
        book.update_settings(conn, _key(who, mode), **changes)
        if body.enabled is not None:
            book.set_enabled(conn, _key(who, mode), body.enabled)
    except book.PaperError as e:
        raise HTTPException(400, str(e)) from e
    detail = {**changes, **({"enabled": body.enabled} if body.enabled is not None else {})}
    audit.record(
        conn,
        now=_st(request).clock.now(),
        action="paper.settings_changed",
        actor_user_id=who.session.user_id,
        target_type="paper_account",
        target_id=str(_key(who, mode)),
        detail=detail,
    )
    return {"ok": True}


@router.get("/summary")
def summary(
    request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, Any]:
    uid = _key(who, mode)
    _own(conn, who, mode)
    ledger = book.load(conn, uid)
    held = ledger.quantities()
    prices: dict[int, Decimal] = dict(
        conn.execute(
            "SELECT DISTINCT ON (instrument_id) instrument_id, close FROM bar_1d WHERE instrument_id = ANY(%s) AND ts <= %s ORDER BY instrument_id, ts DESC",
            (list(held), _st(request).clock.now()),
        ).fetchall()
    )
    symbols: dict[int, str] = dict(
        conn.execute(
            "SELECT instrument_id, symbol FROM instrument WHERE instrument_id = ANY(%s)",
            (list(held),),
        ).fetchall()
    )
    marks = {
        iid: prices.get(iid, ledger.cost_basis(iid) / q) for iid, q in held.items()
    }  # no price yet: valued at cost
    equity, pnl = ledger.equity(marks), ledger.pnl(marks)
    heads_up = _heads_up(request, conn, list(held))
    positions = [
        {"instrument_id": iid, "symbol": symbols[iid], "qty": _s(q), "avg_cost": _s(ledger.cost_basis(iid) / q), "last_price": _s(marks[iid]), "value": _s(q * marks[iid]), "upcoming": heads_up.get(iid, []), "unrealized": _s(q * marks[iid] - ledger.cost_basis(iid))}
        for iid, q in sorted(held.items(), key=lambda kv: symbols[kv[0]])
    ]  # fmt: skip
    curve = conn.execute(
        "SELECT day, equity FROM paper_equity WHERE user_id=%s ORDER BY day", (uid,)
    ).fetchall()
    orders.expire_due(conn, _st(request).clock.now())
    pending = conn.execute(
        "SELECT count(*) FROM paper_order WHERE user_id=%s AND status='PENDING'", (uid,)
    ).fetchone()
    assert pending is not None
    return {
        "equity": _s(equity), "cash": _s(ledger.cash), "invested": _s(equity - ledger.cash),
        "pnl": {"realized": _s(pnl.realized), "unrealized": _s(pnl.unrealized), "fees": _s(pnl.fees), "net": _s(pnl.net)},
        "positions": positions, "equity_curve": [{"day": d.isoformat(), "equity": _s(e)} for d, e in curve], "pending_orders": int(pending[0]),
    }  # fmt: skip


@router.get("/journal")
def journal_view(who: CurrentUser, conn: WConn, mode: Venue = "paper") -> dict[str, Any]:
    """Every closed trade (FIFO from the filled orders) with the reason at entry and exit, the Rise-odds rank at entry, days held and what it earned after costs."""
    uid = _key(who, mode)
    _own(conn, who, mode)
    rows = conn.execute(
        "SELECT o.instrument_id, i.symbol, o.fill_day, o.side, o.qty, o.fill_price,"
        " coalesce((SELECT sum((l->>1)::numeric) FROM jsonb_array_elements(o.fill_charges->'lines') l), 0), o.reason, r.pct"
        " FROM paper_order o JOIN instrument i USING (instrument_id)"
        " LEFT JOIN rise_odds r ON r.instrument_id=o.instrument_id AND r.day=o.decision_day AND r.horizon=5 AND o.side='BUY'"
        " WHERE o.user_id=%s AND o.status='FILLED' ORDER BY o.fill_day, o.filled_at", (uid,)
    ).fetchall()  # fmt: skip
    done = journal.trades(
        [
            journal.Fill(a, b, c, d, e, f, g, h, None if k is None else float(k))
            for a, b, c, d, e, f, g, h, k in rows
        ]
    )
    sm = journal.summary(done)
    return {
        "summary": {**sm, "net_pnl": _s(sm["net_pnl"]), "win_rate_pct": sm["win_rate_pct"], "avg_return_pct": sm["avg_return_pct"], "avg_days": sm["avg_days"]},
        "trades": [
            {"symbol": t.symbol, "qty": _s(t.qty), "entry_day": t.entry_day.isoformat(), "exit_day": t.exit_day.isoformat(), "entry_price": _s(t.entry_price), "exit_price": _s(t.exit_price),
             "entry_reason": t.entry_reason, "exit_reason": t.exit_reason, "entry_odds_pct": t.entry_odds_pct, "pnl": _s(t.pnl), "return_pct": float(t.return_pct), "days": t.days}
            for t in reversed(done)  # newest first
        ],
    }  # fmt: skip


RISK_DAYS = 260
SPLIT_JUMP = 0.4  # a one-day move beyond this in a close that is not split-adjusted is a corporate action, not a return: that day is left out for the stock


@router.get("/risk")
def risk_view_(
    request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, Any]:
    """The book as one portfolio: concentration, sectors, how alike the holdings move, volatility and beta against the Nifty 500, and the equity curve's worst fall."""
    s = summary(request, who, conn, mode)
    pos = s["positions"]
    values = {p["symbol"]: float(p["value"]) for p in pos}
    ids = {p["symbol"]: p["instrument_id"] for p in pos}
    day = _st(request).clock.now().astimezone(IST).date()
    sec = sectors_data.sectors_on(conn, day)

    def rets(rows: list[tuple[Any, ...]]) -> dict[Any, float]:
        out: dict[Any, float] = {}
        for (_, c0), (d1, c1) in zip(rows, rows[1:], strict=False):
            r = float(c1) / float(c0) - 1 if c0 else 0.0
            if abs(r) <= SPLIT_JUMP:
                out[d1] = r
        return out

    returns = {
        sym: rets(conn.execute(
            "SELECT d, close FROM (SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date AS d, close, row_number() OVER (PARTITION BY ts ORDER BY dataset_version DESC) rn"
            " FROM bar_1d WHERE instrument_id=%s AND source='nse') x WHERE rn=1 ORDER BY d DESC LIMIT %s", (iid, RISK_DAYS)
        ).fetchall()[::-1])
        for sym, iid in ids.items()
    }  # fmt: skip
    mkt = rets(conn.execute(
        "SELECT trade_date, close FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 500' ORDER BY trade_date DESC LIMIT %s", (RISK_DAYS,)
    ).fetchall()[::-1])  # fmt: skip
    out = risk_view.analyse(
        values, float(s["cash"]), returns, mkt, {sym: sec.get(iid) for sym, iid in ids.items()}
    )
    out["equity_drawdown_pct"] = risk_view.max_drawdown(
        [float(c["equity"]) for c in s["equity_curve"]]
    )
    out["equity"] = s["equity"]
    return out


def _order(
    o: dict[str, Any],
    heads_up: dict[int, list[dict[str, Any]]],
    ticks: dict[int, Decimal | None],
) -> dict[str, Any]:
    return {
        "order_id": str(o["order_id"]), "instrument_id": o["instrument_id"], "symbol": o["symbol"], "side": o["side"], "qty": _s(o["qty"]), "ref_price": _s(o["ref_price"]),
        "reason": o["reason"], "status": o["status"], "decision_day": o["decision_day"].isoformat(), "created_at": o["created_at"].isoformat(),
        "expires_at": o["expires_at"].isoformat(), "fill_price": _opt(o["fill_price"]), "fill_commission": _opt(o["fill_commission"]),
        "fill_day": None if o["fill_day"] is None else o["fill_day"].isoformat(), "failure": o["failure"], "order_type": o["order_type"], "limit_price": _opt(o["limit_price"]),
        "tick_size": _opt(ticks.get(o["instrument_id"])),
        "upcoming": heads_up.get(o["instrument_id"], []) if o["status"] in OPEN else [],  # nothing left to warn about once decided
    }  # fmt: skip


@router.get("/orders")
def list_orders(
    request: Request,
    who: CurrentUser,
    conn: WConn,
    status: str | None = Query(default=None, max_length=100),
    mode: Venue = "paper",
) -> dict[str, Any]:
    wanted = None if status is None else [s for s in status.split(",") if s in STATUSES]
    if wanted is not None and not wanted:
        return {"orders": []}
    orders.expire_due(
        conn, _st(request).clock.now()
    )  # the status must be true when it is read: the periodic job may not have run yet
    rows = orders.list_orders(conn, _key(who, mode), statuses=wanted)
    heads_up = _heads_up(request, conn, [o["instrument_id"] for o in rows if o["status"] in OPEN])
    ticks = {
        i: orders.tick_size(conn, i)
        for i in {o["instrument_id"] for o in rows if o["status"] in OPEN}
    }
    return {"orders": [_order(o, heads_up, ticks) for o in rows]}


class ApproveBody(BaseModel):
    order_type: Literal["MARKET", "LIMIT"] = "MARKET"
    limit_price: Decimal | None = None


def _answer(
    action: str,
    order_id: str,
    request: Request,
    who: CurrentUser,
    conn: WConn,
    how: ApproveBody | None = None,
    mode: Venue = "paper",
) -> dict[str, bool]:
    try:
        oid = UUID(order_id)
    except ValueError as e:
        raise HTTPException(404, "no such order") from e
    now = _st(request).clock.now()
    try:
        if action == "approved":
            how = how or ApproveBody()
            orders.approve(
                conn,
                oid,
                user_id=_key(who, mode),
                now=now,
                order_type=how.order_type,
                limit_price=how.limit_price,
            )
        else:
            orders.reject(conn, oid, user_id=_key(who, mode), now=now)
    except orders.OrderError as e:
        raise HTTPException(404 if str(e) == "no such order" else 400, str(e)) from e
    audit.record(
        conn,
        now=now,
        action=f"paper.order_{action}",
        actor_user_id=who.session.user_id,
        target_type="paper_order",
        target_id=order_id,
    )
    return {"ok": True}


@router.post("/orders/{order_id}/approve")
def approve_order(
    order_id: str,
    request: Request,
    who: CurrentUser,
    conn: WConn,
    body: ApproveBody | None = None,
    mode: Venue = "paper",
) -> dict[str, bool]:
    return _answer("approved", order_id, request, who, conn, body, mode)


@router.post("/orders/{order_id}/reject")
def reject_order(
    order_id: str, request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, bool]:
    return _answer("rejected", order_id, request, who, conn, None, mode)


@router.get("/runs")
def runs(who: CurrentUser, conn: WConn, mode: Venue = "paper") -> dict[str, Any]:
    rows = conn.execute(
        "SELECT r.decision_day, r.status, r.detail, r.strategy_version, r.created_at,"
        " (SELECT count(*) FROM paper_order o WHERE o.user_id = r.user_id AND o.decision_day = r.decision_day)"
        " FROM paper_run r WHERE r.user_id=%s ORDER BY r.decision_day DESC LIMIT 30",
        (_key(who, mode),),
    ).fetchall()
    return {
        "runs": [
            {
                "decision_day": day.isoformat(),
                "status": status,
                "reason": detail.get("reason"),
                "orders": int(n),
                "universe": (detail.get("universe") or {}).get("universe"),
                "strategy_version": version,
                "created_at": created.isoformat(),
            }
            for day, status, detail, version, created, n in rows
        ]
    }
