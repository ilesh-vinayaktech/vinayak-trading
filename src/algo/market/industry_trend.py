# ruff: noqa: E501
"""Which sectors are moving ahead of the market and which are lagging, over five years (owner asked 2026-11-23). A group is any list of stocks (a sector index's members; groups may overlap). Pure: closes and traded values in, numbers out; statistics, so floats.

For a window (t0, t1) the group's relative strength is the MEDIAN return of its liquid stocks minus the median return of every liquid stock in the market universe (the Nifty 500 list), in percentage points. A stock counts only if its
20-session median traded value at t0 (the START, so nothing later leaks in) was at least MIN_TURNOVER and it has a close at both ends; a group needs MIN_STOCKS such stocks, else it is listed under `skipped`.
Strength is the 6-month (126 session) figure; its direction is the 3-month (63 session) figure: still ahead (or behind) of the market over the latest quarter. Phase: Strong = ahead over 6 months and over 3, Fading = ahead over 6 but behind over 3, Recovering = behind over 6 but ahead over 3, Weak = behind over both. History: one relative figure for each of the last QUARTERS quarters and each of the last YEARS full calendar years (plus the year so far).
A description of what happened, NOT a forecast: our own study (scripts/study_sector_rotation.py) found the 63-day top-3 rule failed its frozen test; 126 days is only a lead."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

MIN_STOCKS = 5
MIN_TURNOVER = 5e7  # rupees a day (Rs 5 crore), same floor as the studies
WINDOWS = {"m1": 21, "m3": 63, "m6": 126, "m12": 252}
TREND_GAP = 63
QUARTERS, YEARS = 20, 5
MIN_SESSIONS = 330  # a year of returns plus the lookback for the trend


def phase(strength: float, trend: float) -> str:
    """Named differently from the sector-index rotation quadrants (Leading, Improving, ...) on purpose: those are a short-term view against the index's own norm, these are 6 and 3 months against the market."""
    if strength > 0:
        return "Strong" if trend >= 0 else "Fading"
    return "Recovering" if trend > 0 else "Weak"


def _excess(
    close: NDArray[Any],
    ok: NDArray[Any],
    groups: dict[str, list[int]],
    market: list[int],
    r0: int,
    r1: int,
) -> dict[str, float]:
    """Group median return minus market median return over rows r0 to r1, in points; only for groups with MIN_STOCKS eligible stocks. Groups may overlap (a bank index inside a financial one)."""
    ret = close[r1] / close[r0] - 1
    good = ok[r0] & np.isfinite(ret)
    allj = [j for j in market if good[j]]
    if not allj:
        return {}
    mkt = float(np.median(ret[allj]))
    out = {}
    for g, js in groups.items():
        mine = [j for j in js if good[j]]
        if len(mine) >= MIN_STOCKS:
            out[g] = 100 * (float(np.median(ret[mine])) - mkt)
    return out


def _period_ends(days: pd.DatetimeIndex, freq: str) -> list[tuple[str, int, bool]]:
    """(label, last row of the period, partial) for every period; a period still running at the end of the data is partial."""
    per = days.to_period(freq)
    last = np.nonzero(per[1:] != per[:-1])[0].tolist() + [len(days) - 1]
    return [(str(per[r]), int(r), r == len(days) - 1) for r in last]


def _history(
    close: NDArray[Any],
    ok: NDArray[Any],
    groups: dict[str, list[int]],
    market: list[int],
    ends: list[tuple[str, int, bool]],
    n: int,
    keep_partial: bool = True,
) -> list[tuple[str, bool, dict[str, float]]]:
    """Relative strength over each period, from the previous period's last session to its own: the last `n` finished periods and the one still running."""
    out = [
        (lab, part, _excess(close, ok, groups, market, ends[i - 1][1], r))
        for i, (lab, r, part) in enumerate(ends)
        if i > 0
    ]
    done = [x for x in out if not x[1]][-n:]
    return done + [x for x in out if x[1]] if keep_partial else done


def analyse(
    close_df: pd.DataFrame,
    traded_df: pd.DataFrame,
    members: Mapping[str, Sequence[int]],
    universe: Sequence[int],
) -> dict[str, Any] | None:
    """`members`: group name -> instrument ids (groups may overlap); `universe`: every instrument the market median is taken over (columns of the frames are instrument ids)."""
    if len(close_df) < MIN_SESSIONS:
        return None
    have = {int(c) for c in close_df.columns}
    cols = sorted(have & (set(universe) | {i for ids in members.values() for i in ids}))
    at = {c: j for j, c in enumerate(cols)}
    close = close_df[cols].to_numpy(dtype="float64")
    liquid = (traded_df[cols].rolling(20, min_periods=10).median() >= MIN_TURNOVER).to_numpy()
    ok = liquid & np.isfinite(close)
    groups = {g: [at[i] for i in ids if i in at] for g, ids in members.items()}
    market = [at[i] for i in universe if i in at]
    T = len(close) - 1
    now = {k: _excess(close, ok, groups, market, T - n, T) for k, n in WINDOWS.items()}
    before = _excess(close, ok, groups, market, T - TREND_GAP - WINDOWS["m6"], T - TREND_GAP)
    names = sorted(now["m6"], key=lambda g: -now["m6"][g])
    rank_before = {g: i + 1 for i, g in enumerate(sorted(before, key=lambda g: -before[g]))}
    sma200 = pd.DataFrame(close).rolling(200, min_periods=150).mean().to_numpy()[T]
    days = pd.DatetimeIndex(close_df.index)
    qx = _history(close, ok, groups, market, _period_ends(days, "Q"), QUARTERS)
    yx = _history(close, ok, groups, market, _period_ends(days, "Y"), YEARS, keep_partial=True)
    industries = []
    for g in names:
        mine = [j for j in groups[g] if ok[T, j]]
        strength, trend = now["m6"][g], now["m3"].get(g, 0.0)
        full_years = [x for x in yx if not x[1] and g in x[2]]
        industries.append({
            "name": g,
            "stocks": len(mine),
            "rank": names.index(g) + 1,
            "rank_before": rank_before.get(g),
            "rs": {k: now[k].get(g) for k in WINDOWS},
            "trend": trend,
            "phase": phase(strength, trend),
            "above_200": 100 * float(np.mean(close[T, mine] > sma200[mine])) if mine else None,
            "quarters": [{"quarter": lab, "partial": part, "excess": x.get(g)} for lab, part, x in qx],
            "years": [{"year": lab, "partial": part, "excess": x.get(g)} for lab, part, x in yx],
            "ahead_years": sum(1 for x in full_years if x[2][g] > 0),
            "counted_years": len(full_years),
        })  # fmt: skip
    return {
        "as_of": days[-1].date().isoformat(),
        "industries": industries,
        "skipped": [
            {"name": g, "stocks": int(sum(ok[T, j] for j in js))}
            for g, js in sorted(groups.items())
            if g not in now["m6"]
        ],
    }


def member_strength(close_df: pd.DataFrame, ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    """Which stocks lead and which lag INSIDE one group: each stock's return over 1, 3, 6 and 12 months minus the group's median return, in points (the median stock is zero), and its rank by the 6-month figure (1 = the leader).
    Every member with prices counts, liquid or not (this is a list to read, not a statistic); a window a stock has no prices for is None."""
    cols = {int(c) for c in close_df.columns}
    have = [i for i in ids if i in cols]
    if not have or len(close_df) <= WINDOWS["m1"]:
        return {}
    close = close_df[have].to_numpy(dtype="float64")
    T = len(close) - 1
    out: dict[int, dict[str, Any]] = {i: {} for i in have}
    for k, n in WINDOWS.items():
        if T - n < 0:
            for i in have:
                out[i][k] = None
            continue
        ret = close[T] / close[T - n] - 1
        ok = np.isfinite(ret)
        mid = float(np.median(ret[ok])) if ok.any() else 0.0
        for j, i in enumerate(have):
            out[i][k] = 100 * (float(ret[j]) - mid) if ok[j] else None
    ranked = sorted((i for i in have if out[i]["m6"] is not None), key=lambda i: -out[i]["m6"])
    for r, i in enumerate(ranked, start=1):
        out[i]["rank6"] = r
    for i in have:
        out[i].setdefault("rank6", None)
    return out


def summarise(out: dict[str, Any]) -> str:
    """A few plain sentences from the result: who leads, who fades, who is coming back, who lags, and who has been consistently ahead or behind."""
    gs = out["industries"]

    def by(p: str) -> list[str]:
        return [g["name"] for g in gs if g["phase"] == p]

    parts = []
    for label, p, note in (
        ("Strong", "Strong", "ahead of the market over 6 months and over the last 3"),
        ("Fading", "Fading", "ahead over 6 months but behind over the last 3"),
        ("Recovering", "Recovering", "behind over 6 months but ahead over the last 3"),
        ("Weak", "Weak", "behind over both"),
    ):
        names = by(p)
        parts.append(f"{label} ({note}): {', '.join(names) if names else 'none'}.")
    full = [g for g in gs if g["counted_years"] >= YEARS]
    ahead = [g["name"] for g in full if g["ahead_years"] == g["counted_years"]]
    behind = [g["name"] for g in full if g["ahead_years"] == 0]
    if ahead:
        parts.append(f"Consistent: {', '.join(ahead)} ahead of the market in all {YEARS} years.")
    if behind:
        parts.append(
            f"Chronic laggards: {', '.join(behind)} behind the market in all {YEARS} years."
        )
    parts.append(
        "This describes what happened; it does not predict what comes next (our own test of rotating into the leaders did not pass its rule)."
    )
    return " ".join(parts)
