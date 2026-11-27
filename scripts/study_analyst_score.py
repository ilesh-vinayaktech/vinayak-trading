# ruff: noqa: E501
"""Analyst-score study (2026-11-24): does a hand-built technical checklist score pick winners? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

The owner asked for a stock call from technicals/fundamentals "like an analyst". The score below is the close-only half of that checklist (volume,
ownership, insider and fundamentals are not here: fundamentals before 2025 exist only for today's Nifty 500, see memory fundamentals-universe-bias).
Weights were chosen by judgment, NOT fitted; they are frozen here and must not change after the first run.
  ANALYST  trend 40 (above 200/50/20-day average, 50-day average rising) + 60/120-day return 15 + MACD histogram 12 + RSI band 8 + place in 252-day range 8
  TREND    the trend 40 only (is the extra checklist worth anything over plain trend?)
Run through study_baselines.main (same liquid universe, Rs 10 lakh, N=10 monthly, next-open fills, DB costs + slippage, random band, monthly equal-weight basket, DEV DATA ONLY <2025).
Also prints rank IC of the score against the next 1, 5, 20 session close-to-close return (all stocks with a score; no liquidity filter: close-only input), per year.
Pass rule (frozen): an economic AND relative pass needs CAGR above the RANDOM p95 AND monthly excess CI above 0. Anything less = no edge. Holdout is NOT read.
usage: study_analyst_score.py [--db URL] [--draws 20] | --selftest"""

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_baselines as sb


def _sg(x: pd.DataFrame) -> pd.DataFrame:
    return np.sign(x).where(x.notna())


def trend_part(C: pd.DataFrame) -> pd.DataFrame:
    ma20, ma50, ma200 = (C.rolling(n, min_periods=n).mean() for n in (20, 50, 200))
    return (
        15 * _sg(C / ma200 - 1)
        + 10 * _sg(C / ma50 - 1)
        + 5 * _sg(C / ma20 - 1)
        + 10 * _sg(ma50 / ma50.shift(10) - 1)
    )


def analyst_part(C: pd.DataFrame) -> pd.DataFrame:
    r60, r120 = C / C.shift(60) - 1, C / C.shift(120) - 1
    macd = C.ewm(span=12, min_periods=26).mean() - C.ewm(span=26, min_periods=26).mean()
    h = macd - macd.ewm(span=9, min_periods=9).mean()
    d = C.diff()
    up, dn = d.clip(lower=0).rolling(14).mean(), (-d.clip(upper=0)).rolling(14).mean()
    rsi = 100 - 100 / (1 + up / dn.where(dn > 0))
    rsi = rsi.where(dn > 0, 100).where(dn.notna())
    nh = C / C.rolling(252, min_periods=200).max()
    return (
        r60.clip(-0.3, 0.3) / 0.3 * 10
        + r120.clip(-0.4, 0.4) / 0.4 * 5
        + 8 * (h > 0)
        + 4 * (h > h.shift(1))
        - 6 * (h < 0)
        - 3 * (h < h.shift(1))
        + np.where(
            (rsi >= 50) & (rsi <= 68),
            8,
            np.where((rsi > 78) | (rsi < 35), -8, np.where(rsi < 45, -4, 0)),
        )
        + np.where(nh > 0.92, 8, np.where(nh < 0.6, -8, 0))
    )


def score_frames(C: pd.DataFrame) -> dict[str, pd.DataFrame]:
    t = trend_part(C)
    a = t + analyst_part(C).where(t.notna())  # a stock needs a full 200-day trend to be scored
    return {"ANALYST": a, "TREND": t}


def rank_ic(S: pd.DataFrame, C: pd.DataFrame, h: int) -> pd.Series:
    """Daily Spearman correlation of the score with the return of the next h sessions, then the mean per year."""
    fwd = C.shift(-h) / C - 1
    ic = S.rank(axis=1).corrwith(fwd.rank(axis=1), axis=1).dropna()
    return ic.groupby(ic.index.year).mean()


def analyst_scores(C: pd.DataFrame) -> dict[str, np.ndarray]:
    fr = score_frames(C)
    if len(C) > 500:  # the real run, not the self-test
        print(
            "\nRANK IC of the score vs the next h sessions (close to close; includes the overnight-reversal effect), mean per year"
        )
        for nm, S in fr.items():
            for h in (1, 5, 20):
                s = rank_ic(S, C, h)
                print(
                    f"  {nm:8s} h={h:2d}  "
                    + "  ".join(f"{y}:{v:+.3f}" for y, v in s.items())
                    + f"  | mean {s.mean():+.3f}, positive years {int((s > 0).sum())}/{len(s)}"
                )
    return {k: v.to_numpy() for k, v in fr.items()}


def selftest() -> None:
    rng = np.random.default_rng(3)
    C = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, (420, 6)), axis=0)))
    full = score_frames(C)
    for (
        nm,
        S,
    ) in full.items():  # no look-ahead: truncating the data at t leaves the score at t unchanged
        for t in (260, 330, 419):
            assert np.allclose(
                score_frames(C.iloc[: t + 1])[nm].iloc[t], S.iloc[t], equal_nan=True
            ), nm
    up = pd.DataFrame(
        {0: 100 * 1.003 ** np.arange(300), 1: 100 * 0.997 ** np.arange(300)}
    )  # steady riser vs steady faller
    s = trend_part(up).iloc[-1]
    assert s[0] > 0 > s[1], s
    assert full["ANALYST"].iloc[:199].isna().all().all(), "no score before 200 bars of history"
    print("selftest ok: scores causal, riser > faller, no score before 200 bars")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--draws", type=int, default=20)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        sb.scores = analyst_scores  # study_baselines.main calls scores(C): run our frozen scores through the same engine
        sb.main(a.db, a.draws)
