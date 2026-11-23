# ruff: noqa: E501
"""Which industries are moving ahead of the market and which are lagging, over five years (owner asked 2026-11-23). Pure: closes and traded values in, numbers out; statistics, so floats.

For a window (t0, t1) the industry's relative strength is the MEDIAN return of its liquid stocks minus the median return of every classified liquid stock, in percentage points. A stock counts only if its
20-session median traded value at t0 (the START, so nothing later leaks in) was at least MIN_TURNOVER and it has a close at both ends; an industry needs MIN_STOCKS such stocks, else it is listed under `skipped`.
Strength is the 6-month (126 session) figure; its direction is the 3-month (63 session) figure: still ahead (or behind) of the market over the latest quarter. Phase (as in a rotation graph): Leading = ahead over 6 months and over 3, Weakening = ahead over 6 but behind over 3,
Improving = behind over 6 but ahead over 3, Lagging = behind over both. History: one relative figure for each of the last QUARTERS quarters and each of the last YEARS full calendar years (plus the year so far).
A description of what happened, NOT a forecast: our own study (scripts/study_sector_rotation.py) found the 63-day top-3 rule failed its frozen test; 126 days is only a lead."""

from __future__ import annotations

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
    if strength > 0:
        return "Leading" if trend >= 0 else "Weakening"
    return "Improving" if trend > 0 else "Lagging"


def _excess(
    close: NDArray[Any], ok: NDArray[Any], groups: dict[str, list[int]], r0: int, r1: int
) -> dict[str, float]:
    """Industry median return minus market median return over rows r0 to r1, in points; only for industries with MIN_STOCKS eligible stocks."""
    ret = close[r1] / close[r0] - 1
    good = ok[r0] & np.isfinite(ret)
    allj = [j for js in groups.values() for j in js if good[j]]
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
    ends: list[tuple[str, int, bool]],
    n: int,
    keep_partial: bool = True,
) -> list[tuple[str, bool, dict[str, float]]]:
    """Relative strength over each period, from the previous period's last session to its own: the last `n` finished periods and the one still running."""
    out = [
        (lab, part, _excess(close, ok, groups, ends[i - 1][1], r))
        for i, (lab, r, part) in enumerate(ends)
        if i > 0
    ]
    done = [x for x in out if not x[1]][-n:]
    return done + [x for x in out if x[1]] if keep_partial else done


def analyse(
    close_df: pd.DataFrame, traded_df: pd.DataFrame, sector_of: dict[int, str]
) -> dict[str, Any] | None:
    if len(close_df) < MIN_SESSIONS:
        return None
    cols = [c for c in close_df.columns if sector_of.get(int(c))]
    close = close_df[cols].to_numpy(dtype="float64")
    liquid = (traded_df[cols].rolling(20, min_periods=10).median() >= MIN_TURNOVER).to_numpy()
    ok = liquid & np.isfinite(close)
    groups: dict[str, list[int]] = {}
    for j, c in enumerate(cols):
        groups.setdefault(sector_of[int(c)], []).append(j)
    T = len(close) - 1
    now = {k: _excess(close, ok, groups, T - n, T) for k, n in WINDOWS.items()}
    before = _excess(close, ok, groups, T - TREND_GAP - WINDOWS["m6"], T - TREND_GAP)
    names = sorted(now["m6"], key=lambda g: -now["m6"][g])
    rank_before = {g: i + 1 for i, g in enumerate(sorted(before, key=lambda g: -before[g]))}
    sma200 = pd.DataFrame(close).rolling(200, min_periods=150).mean().to_numpy()[T]
    days = pd.DatetimeIndex(close_df.index)
    qx = _history(close, ok, groups, _period_ends(days, "Q"), QUARTERS)
    yx = _history(close, ok, groups, _period_ends(days, "Y"), YEARS, keep_partial=True)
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


def summarise(out: dict[str, Any]) -> str:
    """A few plain sentences from the result: who leads, who fades, who is coming back, who lags, and who has been consistently ahead or behind."""
    gs = out["industries"]

    def by(p: str) -> list[str]:
        return [g["name"] for g in gs if g["phase"] == p]

    parts = []
    for label, p, note in (
        ("Leading", "Leading", "ahead of the market over 6 months and over the last 3"),
        ("Weakening", "Weakening", "ahead over 6 months but behind over the last 3"),
        ("Improving", "Improving", "behind over 6 months but ahead over the last 3"),
        ("Lagging", "Lagging", "behind over both"),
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
