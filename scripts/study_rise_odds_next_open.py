# ruff: noqa: E501, E741
"""Rise odds at next-open fills (2026-11-22): is the 5-session edge still there when you can only buy at the next open? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
The stored rise-odds scores (kind 'rel', horizon 5; walk-forward models on Kite bars) are made AFTER day t's close. The product measures close[t] -> close[t+5], which assumes buying at the very close that made the signal.
Tradeable alternative: buy at open[t+1], sell at open[t+6] (a 5-session hold). DEV ONLY: scores of days 2023-01-02 .. 2024-12-31 whose t+6 session is before 2025-01-01 (config/research_holdout.json); 2025-26 is NOT read.
Per day the top 5% by score (pct >= 95) are judged; excess = the stock's return less the median return of that day's scored stocks over the same window; cost 0.40% round trip (study_common DB schedule).
Legs of the close-to-close claim: GAP = open[t+1]/close[t]-1 (the overnight move, never capturable), then OPEN-TO-CLOSE = close[t+5]/open[t+1]-1 (buy the open, sell at the t+5 close).
Reading (frozen): the edge is TRADEABLE only if the next-open (open[t+1] -> open[t+6]) mean excess net of 0.40% is > 0 in BOTH 2023 and 2024 AND its month-clustered t (24 months) is >= 2. It is 'mostly overnight' if the GAP leg is > 50% of the close-to-close edge.
Also reported: hit rate, rank IC of the score against the next-open excess, raw (non-excess) mean return.
usage: study_rise_odds_next_open.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
COST = 0.0040
END = "2025-01-01"


def legs(c0: np.ndarray, o1: np.ndarray, c5: np.ndarray, o6: np.ndarray) -> dict[str, np.ndarray]:
    """Returns of one 5-session hold signalled at close c0: close-to-close, next-open to next-open, and the two legs of close-to-close."""
    return {"cc": c5 / c0 - 1, "oo": o6 / o1 - 1, "gap": o1 / c0 - 1, "oc": c5 / o1 - 1}


def selftest() -> None:
    rng = np.random.default_rng(5)
    c0, o1, c5, o6 = (100 * np.exp(rng.normal(0, 0.03, 500)) for _ in range(4))
    r = legs(c0, o1, c5, o6)
    assert np.allclose((1 + r["gap"]) * (1 + r["oc"]) - 1, r["cc"]), (
        "gap and open-to-close compound to close-to-close"
    )
    assert np.allclose(legs(c0, c0, c0 * 1.1, c0 * 1.1)["oo"], 0.1)
    print("selftest ok: the two legs compound to the close-to-close return")


def main(db: str) -> None:
    import psycopg
    from study_common import BARS

    with psycopg.connect(db) as conn:
        sc = pd.DataFrame(
            conn.execute(
                "SELECT day, instrument_id, pct FROM rise_odds WHERE kind='rel' AND horizon=5 AND day >= '2023-01-02' AND day < %s",
                (END,),
            ).fetchall(),
            columns=["day", "iid", "pct"],
        )
        b = pd.DataFrame(
            conn.execute(
                "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8"
                f" FROM {BARS} WHERE source='kite' AND ts >= '2022-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
                (END,),
            ).fetchall(),
            columns=["iid", "d", "o", "c"],
        )
    b["d"] = pd.to_datetime(b["d"])
    O, C = (b.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "c"))
    row = {d: i for i, d in enumerate(O.index)}
    col = {j: k for k, j in enumerate(O.columns)}
    sc["day"] = pd.to_datetime(sc["day"])
    sc["i"] = sc["day"].map(row)
    sc["j"] = sc["iid"].map(col)
    sc = sc.dropna(subset=["i", "j"])
    sc = sc[sc["i"] + 6 < len(O)].copy()
    i, j = sc["i"].to_numpy(int), sc["j"].to_numpy(int)
    On, Cn = O.to_numpy(), C.to_numpy()
    r = legs(Cn[i, j], On[i + 1, j], Cn[i + 5, j], On[i + 6, j])
    for k, v in r.items():
        sc[k] = v
    sc = sc.replace([np.inf, -np.inf], np.nan).dropna(subset=list(r))
    for k in r:  # excess over the median of the day's scored stocks over the same window
        sc[k + "_x"] = sc[k] - sc.groupby("day")[k].transform("median")
    print(
        f"{len(sc):,} scored stock-days, {sc.day.nunique()} days, {sc.day.min().date()} .. {sc.day.max().date()} (dev only); cost {100 * COST:.2f}% per trade\n"
    )
    top = sc[sc["pct"] >= 95]
    print("TOP 5% by score, mean EXCESS return over the day's median stock (5-session hold)")
    for name, d in (
        ("all", top),
        ("2023", top[top.day.dt.year == 2023]),
        ("2024", top[top.day.dt.year == 2024]),
    ):
        cc, oo, gap, oc = (100 * d[k + "_x"].mean() for k in ("cc", "oo", "gap", "oc"))
        print(
            f"  {name:5s} close-to-close {cc:+.2f}% | next-open {oo:+.2f}% (net of cost {oo - 100 * COST:+.2f}%) | legs: overnight gap {gap:+.2f}%, open-to-close {oc:+.2f}% | "
            f"hit {100 * (d['cc_x'] > 0).mean():.1f}% cc, {100 * (d['oo_x'] > 0).mean():.1f}% oo | raw mean oo {100 * d['oo'].mean():+.2f}%  n={len(d):,}"
        )
    cc, gap = top["cc_x"].mean(), top["gap_x"].mean()
    print(f"  overnight gap is {100 * gap / cc:.0f}% of the close-to-close edge")
    m = top.groupby(top.day.dt.to_period("M"))["oo_x"].mean() - COST
    print(
        f"  next-open net of cost by month: mean {100 * m.mean():+.2f}%, t {m.mean() / (m.std(ddof=1) / np.sqrt(len(m))):+.2f} over {len(m)} months, positive months {(m > 0).sum()}/{len(m)}"
    )
    ic = sc.groupby("day").apply(
        lambda g: g["pct"].corr(g["oo_x"], method="spearman"), include_groups=False
    )
    ic_cc = sc.groupby("day").apply(
        lambda g: g["pct"].corr(g["cc_x"], method="spearman"), include_groups=False
    )
    print(
        f"  mean daily rank IC: vs close-to-close excess {ic_cc.mean():+.4f}, vs next-open excess {ic.mean():+.4f}"
    )
    bot = sc[sc["pct"] <= 25]
    print(
        f"  bottom 25%: lagged the median {100 * (bot['cc_x'] <= 0).mean():.1f}% cc vs {100 * (bot['oo_x'] <= 0).mean():.1f}% oo"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db)
