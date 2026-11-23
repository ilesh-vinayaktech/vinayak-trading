# ruff: noqa: E501, E731, E741
"""Rank-signal overlay on trend ride v2 and trend pullback v2 (2026-11-22). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
Question: can the frozen rank signal (rank_signal.rank_pct, walk-forward, known the morning before the open) cut loss or add profit when it is laid over the two strategies?
Base = exactly study_early_sell.py: entry (ride: close over the prior 20-session high & UP; pullback: close > SMA200 & RSI5 < 30) & liquid & strong gate & 20-session cooldown;
sell = 3 closes under EMA50 | 4 ATR chandelier; 10 slots, ordered by 126-session return; next-open fills; DB cost schedule at Rs 10,000/order. Dev years 2020-24 ONLY (holdout never read).
Overlays (3 per strategy = 6 new ideas, added to data/research/trial_ledger.csv):
  EXIT  : sell also when the rank is below 75 (or absent) on 2 closes in a row (the rank signal's own SELL rule, applied stateless); cooldown follows the sell rule
  ENTRY : buy only when the day's rank is >= 75 (top 25%)
  BOTH  : both
Placebo: the same overlay with each stock's own rank series circularly time-shifted by a random 60-500 sessions (8 seeds): keeps its distribution and persistence, breaks its link to the stock's future prices; shows what the overlay does by exposure/churn alone.
AMENDMENT (2026-11-22, before any overlay result was read): the first placebo shuffled ranks across stocks within each day; that destroys persistence, a random rank sell then fires almost daily and the 20-session cooldown blocks every entry (zero trades, run crashed). Replaced by the time shift.
Reading (frozen): an overlay is worth a follow-up only if ALL hold vs the same strategy's BASE: Calmar higher by >= 0.15; net CAGR not lower by more than 3 points; better net return in >= 3 of 5 years;
Calmar above ALL 8 placebos. It is called an EDGE only if the paired monthly-clustered t of its daily net return minus BASE also clears the ledger hurdle (scripts/trial_ledger.py, ~3.5); otherwise a LEAD.
Anything else: FAIL, no overlay. A PASS/LEAD is dev-only evidence; the rank model's and ride v2's holdouts are spent, so it goes to forward paper trading only (new strategy id v3).
usage: study_rank_overlay.py [--db URL] | --selftest"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

os.environ.setdefault("STUDY_ORDER_VALUE", "10000")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_common import BARS, Costs, describe, flat_cost  # noqa: E402,I001

N, CD, FIRST, KEEP_TOP, SEEDS = 10, 20, 2020, 75.0, 8


def rank_sell(R: pd.DataFrame) -> pd.DataFrame:
    """True when the rank is below KEEP_TOP or absent on 2 closes in a row (an absent rank = left the liquid universe = a sell signal, as in the rank rule)."""
    return (~(R >= KEEP_TOP)).astype(int).rolling(2).sum() == 2


def shift_rank(R: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Each stock's own rank series rolled in time by a random 60-500 sessions."""
    rng, a = np.random.default_rng(seed), R.to_numpy(float)
    out = np.column_stack([np.roll(a[:, j], int(rng.integers(60, 501))) for j in range(a.shape[1])])
    return pd.DataFrame(out, index=R.index, columns=R.columns)


def trades(sig, out, o):
    T, S = sig.shape
    rec = []
    for s in range(S):
        ex_all, t = np.flatnonzero(out[:, s]), 0
        while t < T - 2:
            if not sig[t, s]:
                t += 1
                continue
            e = t + 1
            nxt = ex_all[(ex_all >= e) & (ex_all < T - 1)]
            if nxt.size == 0 or not np.isfinite(o[e, s]):
                break
            x = int(nxt[0]) + 1
            if np.isfinite(o[x, s]):
                rec.append((t, o[x, s] / o[e, s] - 1, x - e))
            t = x
    return pd.DataFrame(rec, columns=["t", "ret", "days"]).astype(
        {"t": int, "ret": float, "days": int}
    )


def portfolio(sig, out, order, cost, o, c):
    T = sig.shape[0]
    ret, held, sell, buy = np.zeros(T), set(), set(), []
    for t in range(1, T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - cost
            held.add(s)
        ret[t] = r / N
        sell = {s for s in held if out[t, s]}
        cand = np.flatnonzero(sig[t])
        cand = [int(s) for s in cand[np.argsort(order[t, cand], kind="stable")] if s not in held]
        buy = [s for s in cand if t + 1 < T and np.isfinite(o[t + 1, s])][
            : max(N - (len(held) - len(sell)), 0)
        ]
    return ret


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


def paired_t(a: np.ndarray, b: np.ndarray, months: pd.PeriodIndex) -> float:
    d = pd.Series(a - b).groupby(months).mean()
    return float(d.mean() / (d.std(ddof=1) / np.sqrt(len(d))))


def selftest() -> None:
    idx = pd.date_range("2024-01-01", periods=6)
    R = pd.DataFrame(
        {0: [90, 80, 70, 60, 90, 90], 1: [60, 60, np.nan, 90, 90, 60], 2: [np.nan] * 6},
        index=idx,
        dtype=float,
    )
    rs = rank_sell(R)
    assert rs[0].tolist() == [False, False, False, True, False, False], (
        "stock 0: 70 then 60 -> sell on the second day"
    )
    assert rs[2].tolist() == [False] + [True] * 5, "absent rank counts as a sell signal"
    big = pd.DataFrame(np.random.default_rng(0).uniform(0, 100, (700, 3)), columns=[0, 1, 2])
    sh = shift_rank(big, 1)
    assert np.allclose(
        np.sort(sh.to_numpy(), axis=0), np.sort(big.to_numpy(), axis=0)
    ) and not np.allclose(sh.to_numpy(), big.to_numpy()), (
        "shift keeps each stock's values, moves them in time"
    )
    a, b = np.array([0.01, 0.0, 0.02, 0.0]), np.zeros(4)
    assert (
        paired_t(a, b, pd.PeriodIndex(["2024-01", "2024-01", "2024-02", "2024-02"], freq="M")) > 0
    )
    print("selftest ok: rank sell rule, shift placebo, paired t")


def main(db: str) -> None:
    import psycopg

    END = json.loads(
        (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
    )["holdout_start"]
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
        ).fetchall()  # fmt: skip
        rk = conn.execute(
            "SELECT day, instrument_id, rank_pct::float8 FROM rank_signal WHERE day >= '2018-12-01' AND day < %s AND rank_pct IS NOT NULL",
            (END,),
        ).fetchall()
        print(describe(Costs(conn)))
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    O, H, L, C, V = (
        d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
    )
    R = (
        pd.DataFrame(rk, columns=["d", "iid", "r"])
        .pivot(index="d", columns="iid", values="r")
        .reindex(index=C.index, columns=C.columns)
    )
    T, S = C.shape
    idx = pd.DatetimeIndex(C.index)
    liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
    ready = C.notna().cumsum() >= 252
    ema50 = C.ewm(span=50, adjust=False).mean()
    pc = C.shift(1)
    tr = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
    atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    top = H.rolling(22).max()
    up = (C > ema50) & (ema50 > ema50.shift(10) * 1.005)
    rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
    strong = up & (C >= 0.90 * C.rolling(252).max()) & (rs >= 0.80)
    index_ret = C.pct_change().where(liq).mean(axis=1).fillna(0).to_numpy()
    o, c = O.to_numpy(float), C.to_numpy(float)
    base = liq & ready
    delta = C.diff()
    gain, loss = (
        delta.clip(lower=0).ewm(alpha=1 / 5, adjust=False).mean(),
        (-delta.clip(upper=0)).ewm(alpha=1 / 5, adjust=False).mean(),
    )
    rsi5 = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    ENTRY = {
        "ride": (C > pc.rolling(20).max()) & up,
        "pullback": (C > C.rolling(200).mean()) & (rsi5 < 30),
    }
    BASE_SELL = ((C < ema50).rolling(3).sum() == 3) | (C <= top - 4 * atr)
    COST, order = flat_cost(), -np.nan_to_num(rs.to_numpy(float), nan=-1.0)
    keep = np.asarray(idx.year >= FIRST)
    months = pd.PeriodIndex(idx[keep], freq="M")
    yrs_ix = [np.asarray(idx.year == y) for y in range(2020, 2025)]
    ic, idd, ik = stats(index_ret[keep])
    cov = float(R.notna().to_numpy()[keep].any(axis=1).mean())
    print(
        f"panel {T} sessions x {S} stocks (to {idx[-1].date()}, holdout unread); rank present on {100 * cov:.0f}% of 2020-24 days; slots {N}; cost {100 * COST:.2f}%/round trip; index CAGR {100 * ic:.1f}% DD {100 * idd:.1f}% Calmar {ik:.2f}"
    )

    def run(ent, use_exit: bool, use_entry: bool, Rm: pd.DataFrame):
        sell = BASE_SELL | rank_sell(Rm) if use_exit else BASE_SELL
        cool = sell.rolling(CD, min_periods=1).max().astype(bool)
        sg = ent & base & strong & ~cool
        if use_entry:
            sg = sg & (Rm >= KEEP_TOP)
        sig, out = sg.to_numpy(), sell.to_numpy()
        tdf = trades(sig, out, o)
        tdf = tdf[np.asarray(idx.year)[tdf.t.to_numpy(int)] >= FIRST]
        return tdf, portfolio(sig, out, order, COST, o, c)

    placebos = [shift_rank(R, k) for k in range(SEEDS)]
    for fam, ent in ENTRY.items():
        print(f"\n== {fam} ==")
        print(
            f"{'variant':<10}{'trades':>7}{'days':>6}{'win%':>6}{'net/trade%':>11}{'netCAGR':>8}{'DD':>7}{'Calmar':>7}  net by year 2020-24           {'t vs base':>9}  placebo Calmar min/med/max  beats"
        )
        res = {}
        for name, (ue, un) in {
            "BASE": (False, False),
            "EXIT": (True, False),
            "ENTRY": (False, True),
            "BOTH": (True, True),
        }.items():
            tdf, n = run(ent, ue, un, R)
            nc, nd, nk = stats(n[keep])
            yrs = [float(np.prod(1 + n[m]) - 1) for m in yrs_ix]
            res[name] = (n, nc, nd, nk, yrs)
            line = (
                f"{name:<10}{len(tdf):>7}{tdf.days.mean():>6.1f}{100 * (tdf.ret > 0).mean():>6.1f}{100 * (tdf.ret.mean() - COST):>11.2f}{100 * nc:>8.1f}{100 * nd:>7.1f}{nk:>7.2f}  "
                + " ".join(f"{100 * y:+4.0f}" for y in yrs)
            )
            if name == "BASE":
                print(line)
                continue
            pk = [stats(run(ent, ue, un, p)[1][keep])[2] for p in placebos]
            t = paired_t(n[keep], res["BASE"][0][keep], months)
            ok = [
                nk >= res["BASE"][3] + 0.15,
                nc >= res["BASE"][1] - 0.03,
                sum(y > b for y, b in zip(yrs, res["BASE"][4], strict=True)) >= 3,
                nk > max(pk),
            ]
            verdict = "FAIL" if not all(ok) else ("EDGE" if abs(t) >= 3.5 else "LEAD")
            print(
                f"{line}  {t:>+9.2f}  {min(pk):.2f}/{float(np.median(pk)):.2f}/{max(pk):.2f}  {sum(nk > p for p in pk)}/{SEEDS}   -> {verdict} (Calmar+.15 {ok[0]}, CAGR {ok[1]}, years {ok[2]}, placebos {ok[3]})",
                flush=True,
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
