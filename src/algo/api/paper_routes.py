# ruff: noqa: E501
"""Paper trading for the signed-in user: their account and settings, what it holds, the orders waiting for their answer.

Every route acts on the caller's own account (no user id in any path), so nobody can reach anyone else's; an order id that
is not theirs looks like it does not exist. Money and quantities leave as decimal STRINGS (never floats) and are only ever
formatted by the browser. UNVALIDATED research: nothing here can place a real order."""

from __future__ import annotations

import logging
import os
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, get_args
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from algo.api import zone_routes
from algo.api.security import CurrentUser, PortalSettings, WConn
from algo.data.corporate_actions import upcoming_within
from algo.execution import live_gate, regulatory
from algo.live import heartbeat
from algo.live.market_calendar import IST
from algo.paper import (
    book,
    definitions,
    journal,
    manual,
    orders,
    pending_impact,
    scoreboard,
    snapshot,
    strategy_name,
)
from algo.paper.universe import UNIVERSES
from algo.portal import audit, kite_vault
from algo.portfolio import risk_book, risk_view
from algo.strategies.breakout_ride import BreakoutRideParams
from algo.strategies.rise_tilt import RiseTiltParams
from algo.strategies.trend_pullback import TrendPullbackParams
from algo.strategies.trend_ride import TrendRideParams
from algo.strategy import stage

logger = logging.getLogger(__name__)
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
    marks, symbols = snapshot.marks(conn, ledger, _st(request).clock.now())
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
    declined = conn.execute(
        "SELECT status, coalesce(decision_reason, 'none'), count(*) FROM paper_order WHERE user_id=%s AND status IN ('REJECTED','EXPIRED') GROUP BY 1,2 ORDER BY 3 DESC, 2",
        (uid,),
    ).fetchall()
    return {
        "declined": {
            "rejected": sum(n for st, _, n in declined if st == "REJECTED"),
            "expired": sum(n for st, _, n in declined if st == "EXPIRED"),
            "reasons": [{"reason": r, "count": n} for st, r, n in declined if st == "REJECTED"],
        },
        "summary": {**sm, "net_pnl": _s(sm["net_pnl"]), "win_rate_pct": sm["win_rate_pct"], "avg_return_pct": sm["avg_return_pct"], "avg_days": sm["avg_days"]},
        "trades": [
            {"symbol": t.symbol, "instrument_id": t.instrument_id, "qty": _s(t.qty), "entry_day": t.entry_day.isoformat(), "exit_day": t.exit_day.isoformat(), "entry_price": _s(t.entry_price), "exit_price": _s(t.exit_price),
             "entry_reason": t.entry_reason, "exit_reason": t.exit_reason, "entry_odds_pct": t.entry_odds_pct, "pnl": _s(t.pnl), "return_pct": float(t.return_pct), "days": t.days}
            for t in reversed(done)  # newest first
        ],
    }  # fmt: skip


def _liquid_returns(conn: Any, start: date, end: date) -> list[float]:
    """Percent move from `start` to `end` of the 200 most traded stocks (median traded value over the 90 days before `end`), from Kite's adjusted daily bars: the pool random baskets are drawn from."""
    rows = conn.execute(
        "WITH liquid AS (SELECT instrument_id FROM bar_1d WHERE source='kite' AND ts >= %(end)s::date - 90 AND ts < %(end)s::date + 1"
        " GROUP BY instrument_id ORDER BY percentile_cont(0.5) WITHIN GROUP (ORDER BY close * volume) DESC LIMIT 200)"
        " SELECT (SELECT close FROM bar_1d b WHERE b.instrument_id=l.instrument_id AND b.source='kite' AND b.ts < %(start)s::date + 1 ORDER BY b.ts DESC, b.dataset_version DESC LIMIT 1),"
        " (SELECT close FROM bar_1d b WHERE b.instrument_id=l.instrument_id AND b.source='kite' AND b.ts < %(end)s::date + 1 ORDER BY b.ts DESC, b.dataset_version DESC LIMIT 1)"
        " FROM liquid l",
        {"start": start, "end": end},
    ).fetchall()
    return [float(100 * (b / a - 1)) for a, b in rows if a and b and a > 0]


@router.get("/scoreboard")
def scoreboard_view(who: CurrentUser, conn: WConn, mode: Venue = "paper") -> dict[str, Any]:
    """What this account has earned since it started against the market over the same days, with a verdict that stays `too_early` until there is enough evidence."""
    uid = _key(who, mode)
    acct = _own(conn, who, mode)
    curve = [
        (d, Decimal(e))
        for d, e in conn.execute(
            "SELECT day, equity FROM paper_equity WHERE user_id=%s ORDER BY day", (uid,)
        )
    ]
    bench_id = (
        8 if acct["universe"] == "nifty500" else 1
    )  # Nifty 500 / Nifty 200 total return (gross)
    bench = [
        (d, Decimal(v))
        for d, v in conn.execute(
            "SELECT observation_date, close_value FROM benchmark_observation WHERE benchmark_id=%s ORDER BY observation_date",
            (bench_id,),
        )
    ]
    sm = journal_view(who, conn, mode)["summary"]
    r = scoreboard.build(
        initial_cash=acct["initial_cash"],
        started_on=acct["started_on"],
        curve=curve,
        bench=bench,
        trades=sm["trades"],
        wins=sm["wins"],
    )
    control = None
    if curve and r["return_pct"] is not None:
        control = scoreboard.random_baskets(
            _liquid_returns(conn, acct["started_on"], curve[-1][0]), r["return_pct"]
        )
    return {
        **r,
        "control": control,
        "benchmark": "Nifty 500 total return (gross)"
        if bench_id == 8
        else "Nifty 200 total return (gross)",
        "since": acct["started_on"].isoformat(),
    }


@router.get("/risk")
def risk_view_(
    request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, Any]:
    """The book as one portfolio: concentration, sectors, how alike the holdings move, volatility and beta against the Nifty 500, and the equity curve's worst fall."""
    s = summary(request, who, conn, mode)
    pos = s["positions"]
    out = risk_book.build(
        conn,
        _st(request).clock.now().astimezone(IST).date(),
        {p["symbol"]: float(p["value"]) for p in pos},
        {p["symbol"]: p["instrument_id"] for p in pos},
        float(s["cash"]),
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


@router.get("/orders/impact")
def orders_impact(
    request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, Any]:
    """For each order waiting for an answer: what approving it does to the account (size, loss if the stop is hit, cost, concentration after) with a warning for each limit crossed, and the phase
    of the sector indices the stock belongs to. Facts only: it never blocks an order."""
    uid = _key(who, mode)
    _own(conn, who, mode)
    now = _st(request).clock.now()
    orders.expire_due(conn, now)
    impacts = pending_impact.for_pending(conn, uid, now)
    if impacts:
        phases = _sector_phases(request, who, conn)
        wanted = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT order_id, instrument_id FROM paper_order WHERE order_id = ANY(%s)",
                (list(impacts),),
            ).fetchall()
        }
        for oid, imp in impacts.items():
            imp["sectors"] = phases.get(wanted[oid], [])
    return {"impacts": impacts}


@router.get("/ticket")
def pre_trade_ticket(
    request: Request,
    who: CurrentUser,
    conn: WConn,
    instrument_id: int,
    qty: Annotated[Decimal, Query(gt=0, max_digits=14, decimal_places=4)],
    price: Annotated[Decimal | None, Query(gt=0, max_digits=14, decimal_places=4)] = None,
    mode: Venue = "paper",
) -> dict[str, Any]:
    """The pre-trade ticket for a BUY not placed yet: what it does to the account (size, loss at the stop, cost, concentration) plus announced actions near it. Facts only; the limits still decide at approval."""
    uid = _key(who, mode)
    _own(conn, who, mode)
    now = _st(request).clock.now()
    try:
        ref = price if price is not None else manual._ref_price(conn, instrument_id)  # noqa: SLF001
    except manual.ManualError as e:
        raise HTTPException(400, str(e)) from e
    imp = pending_impact.for_order(
        conn, uid, now, iid=instrument_id, side="BUY", qty=qty, price=ref
    )
    imp["sectors"] = _sector_phases(request, who, conn).get(instrument_id, [])
    return {
        "price": _s(ref),
        "impact": imp,
        "upcoming": _heads_up(request, conn, [instrument_id]).get(instrument_id, []),
    }


def _sector_phases(request: Request, who: Any, conn: Any) -> dict[int, list[dict[str, Any]]]:
    """instrument id -> the sector indices it belongs to with each one's phase and rank among all sectors. Empty when the sector analysis is not available: it must never stop an order being answered."""
    try:
        members, symbol_of, _ = zone_routes._groups(request, conn, "index")
        rot = zone_routes.rotation_view(request, who, conn, by="index")
    except Exception:  # noqa: BLE001  the sector view is a nice-to-have beside an order
        logger.warning("sector phases for the orders screen are not available", exc_info=True)
        return {}
    by_name = {g["name"]: g for g in rot["industries"]}
    out: dict[int, list[dict[str, Any]]] = {}
    for name, ids in members.items():
        g = by_name.get(name)
        if g is None:
            continue
        for i in ids:
            out.setdefault(i, []).append(
                {
                    "name": name,
                    "symbol": symbol_of.get(name),
                    "phase": g["phase"],
                    "rank": g["rank"],
                    "of": len(by_name),
                }
            )
    return out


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
    strategy = strategy_name.of_account(conn, _key(who, mode)) or ""
    return {"orders": [{**_order(o, heads_up, ticks), "strategy": strategy} for o in rows]}


class RejectBody(BaseModel):
    reason: (
        Literal[
            "too_big",
            "weak_sector",
            "bad_chart",
            "too_costly",
            "already_exposed",
            "changed_mind",
            "other",
        ]
        | None
    ) = None
    note: str | None = Field(default=None, max_length=200)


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
    why: RejectBody | None = None,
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
            orders.reject(
                conn,
                oid,
                user_id=_key(who, mode),
                now=now,
                reason=why.reason if why else None,
                note=why.note if why else None,
            )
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
    order_id: str,
    request: Request,
    who: CurrentUser,
    conn: WConn,
    body: RejectBody | None = None,
    mode: Venue = "paper",
) -> dict[str, bool]:
    return _answer("rejected", order_id, request, who, conn, None, mode, body)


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


class ConditionBody(BaseModel):
    left: str = Field(max_length=60)
    op: Literal["<", "<=", ">", ">="]
    right: str = Field(max_length=60)


class ManualBuyBody(BaseModel):
    instrument_id: int
    qty: Decimal = Field(gt=0)
    conditions: list[ConditionBody] = Field(min_length=1, max_length=manual.MAX_CONDITIONS)
    order_type: Literal["MARKET", "LIMIT"] = "MARKET"
    limit_price: Decimal | None = None


def _trade(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "trade_id": str(t["trade_id"]),
        "symbol": t["symbol"],
        "instrument_id": t["instrument_id"],
        "qty": _s(t["qty"]),
        "conditions": t["conditions"],
        "status": t["status"],
        "entry_price": _opt(t["entry_price"]),
        "trigger_detail": t["trigger_detail"],
        "exit_status": t["exit_status"],
        "created_at": t["created_at"].isoformat(),
        "closed_at": None if t["closed_at"] is None else t["closed_at"].isoformat(),
    }


@router.post("/manual-trades")
def manual_buy(
    body: ManualBuyBody, request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, str]:
    """Buy now (the click approves the order) and watch the shares: when any exit condition holds, a sell order is proposed for the owner to answer."""
    key, now = _key(who, mode), _st(request).clock.now()
    _own(conn, who, mode)
    if (
        conn.execute(
            "SELECT 1 FROM instrument WHERE instrument_id=%s", (body.instrument_id,)
        ).fetchone()
        is None
    ):
        raise HTTPException(404, "no such stock")
    try:
        trade_id = manual.create(
            conn, key, iid=body.instrument_id, qty=body.qty, now=now,
            conditions=[c.model_dump() for c in body.conditions], order_type=body.order_type, limit_price=body.limit_price,
        )  # fmt: skip
    except (manual.ManualError, orders.OrderError) as e:
        raise HTTPException(400, str(e)) from e
    audit.record(
        conn,
        now=now,
        action="paper.manual_buy",
        actor_user_id=who.session.user_id,
        target_type="manual_trade",
        target_id=str(trade_id),
    )
    return {"trade_id": str(trade_id)}


@router.get("/manual-trades")
def manual_trades(
    who: CurrentUser, conn: WConn, mode: Venue = "paper", instrument_id: int | None = None
) -> dict[str, Any]:
    return {
        "trades": [
            _trade(t)
            for t in manual.list_trades(conn, _key(who, mode), instrument_id=instrument_id)
        ]
    }


@router.post("/manual-trades/{trade_id}/cancel")
def cancel_manual_trade(
    trade_id: str, request: Request, who: CurrentUser, conn: WConn, mode: Venue = "paper"
) -> dict[str, bool]:
    """Stop watching (the shares stay in the account); a sale already proposed for it is withdrawn."""
    try:
        tid = UUID(trade_id)
    except ValueError as e:
        raise HTTPException(404, "no such trade") from e
    now = _st(request).clock.now()
    try:
        manual.cancel(conn, _key(who, mode), tid, now)
    except manual.ManualError as e:
        raise HTTPException(404 if str(e) == "no such trade" else 400, str(e)) from e
    audit.record(
        conn,
        now=now,
        action="paper.manual_cancel",
        actor_user_id=who.session.user_id,
        target_type="manual_trade",
        target_id=trade_id,
    )
    return {"ok": True}
