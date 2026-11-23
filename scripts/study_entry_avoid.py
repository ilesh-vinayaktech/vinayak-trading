# ruff: noqa: E501, E731, E741
"""Stop-distance avoid filter on trend pullback v2 and trend ride v2 (2026-11-22). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
Trigger: SBIN 2024-08-02 pullback BUY closed only 1.2 ATR above its own chandelier stop and was sold 3 sessions later (the Aug-5 crash). A dip entry is a stock that just fell fast, so it sits near its stop.
Rule tested: skip the entry when (close - chandelier stop) / ATR14 < K, with the stop = 22-session high - 4 ATR (the strategies' sell). K in {1.5, 2.0, 3.0}. 3 K x 2 strategies = 6 new ideas (data/research/trial_ledger.csv).
Base, costs, slots, order, years: exactly study_rank_overlay.py / study_early_sell.py (dev 2020-24 only, holdout never read, 10 slots, DB cost schedule at Rs 10,000/order).
Placebo: keep the same SHARE of entry-days at random (8 seeds), same cooldown: separates "this rule" from "fewer trades".
Reading (frozen): a K is worth a follow-up only if vs BASE: Calmar higher by >= 0.15; net CAGR not lower by more than 3 points; better net return in >= 3 of 5 years; Calmar above ALL 8 placebos.
EDGE only if the paired monthly-clustered t of daily net return vs BASE also reaches the ledger hurdle (~3.5), else LEAD; anything else FAIL (no filter). Also printed: share of trades sold within 10 sessions at a loss ("quick losers").
usage: study_entry_avoid.py [--db URL] | --selftest"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

os.environ.setdefault("STUDY_ORDER_VALUE", "10000")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_rank_overlay as ro
from study_common import BARS, Costs, describe, flat_cost  # noqa: E402,I001

KS, SEEDS, CD, FIRST = (1.5, 2.0, 3.0), 8, 20, 2020


def far_from_stop(C, top, atr, k: float):
    """True when the close is at least k ATR above the chandelier stop (22-session high - 4 ATR)."""
    return (C - (top - 4 * atr)) >= k * atr


def selftest() -> None:
    C = pd.DataFrame({0: [100.0], 1: [100.0]})
    top, atr = pd.DataFrame({0: [110.0], 1: [105.0]}), pd.DataFrame({0: [2.0], 1: [2.0]})
    f = far_from_stop(
        C, top, atr, 1.5
    )  # stock 0: stop 102, close 1 ATR BELOW it -> False; stock 1: stop 97, close exactly 1.5 ATR above -> True
    assert not bool(f[0][0]) and bool(f[1][0]) and not bool(far_from_stop(C, top, atr, 1.6)[1][0])
    print("selftest ok: stop-distance rule")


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
        print(describe(Costs(conn)))
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    O, H, L, C, V = (
        d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
    )
    T, S = C.shape
    idx = pd.DatetimeIndex(C.index)
    liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
    ready = C.notna().cumsum() >= 252
    ema50 = C.ewm(span=50, adjust=False).mean()
    pc = C.shift(1)
    atr = (
        np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
        .ewm(alpha=1 / 14, adjust=False, min_periods=14)
        .mean()
    )
    top = H.rolling(22).max()
    up = (C > ema50) & (ema50 > ema50.shift(10) * 1.005)
    rs = C.pct_change(126).where(liq).rank(axis=1, pct=True)
    strong = up & (C >= 0.90 * C.rolling(252).max()) & (rs >= 0.80)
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
    SELL = ((C < ema50).rolling(3).sum() == 3) | (C <= top - 4 * atr)
    COST, order = flat_cost(), -np.nan_to_num(rs.to_numpy(float), nan=-1.0)
    cool = SELL.rolling(CD, min_periods=1).max().astype(bool)
    keep = np.asarray(idx.year >= FIRST)
    months = pd.PeriodIndex(idx[keep], freq="M")
    yrs_ix = [np.asarray(idx.year == y) for y in range(2020, 2025)]
    out = SELL.to_numpy()
    print(
        f"panel {T} sessions x {S} stocks (to {idx[-1].date()}, holdout unread); slots {ro.N}; cost {100 * COST:.2f}%/round trip"
    )

    def run(sg: pd.DataFrame):
        sig = sg.to_numpy()
        tdf = ro.trades(sig, out, o)
        tdf = tdf[np.asarray(idx.year)[tdf.t.to_numpy(int)] >= FIRST]
        return tdf, ro.portfolio(sig, out, order, COST, o, c)

    for fam, ent in ENTRY.items():
        print(f"\n== {fam} ==")
        print(
            f"{'variant':<9}{'trades':>7}{'days':>6}{'win%':>6}{'quickL%':>8}{'net/trade%':>11}{'netCAGR':>8}{'DD':>7}{'Calmar':>7}  net by year 2020-24           {'t vs base':>9}  placebo Calmar min/med/max  beats"
        )
        sg0 = ent & base & strong & ~cool
        res = {}
        for name, k in (("BASE", None), *((f"K={k}", k) for k in KS)):
            sg = sg0 if k is None else sg0 & far_from_stop(C, top, atr, k)
            tdf, n = run(sg)
            nc, nd, nk = ro.stats(n[keep])
            yrs = [float(np.prod(1 + n[m]) - 1) for m in yrs_ix]
            res[name] = (n, nc, nd, nk, yrs)
            ql = float(((tdf.days <= 10) & (tdf.ret < 0)).mean())
            line = (
                f"{name:<9}{len(tdf):>7}{tdf.days.mean():>6.1f}{100 * (tdf.ret > 0).mean():>6.1f}{100 * ql:>8.1f}{100 * (tdf.ret.mean() - COST):>11.2f}{100 * nc:>8.1f}{100 * nd:>7.1f}{nk:>7.2f}  "
                + " ".join(f"{100 * y:+4.0f}" for y in yrs)
            )
            if k is None:
                print(line)
                continue
            share = float(sg.to_numpy().sum() / max(sg0.to_numpy().sum(), 1))
            pk = []
            for seed in range(SEEDS):
                rng = np.random.default_rng(seed)
                pk.append(
                    ro.stats(
                        run(
                            sg0
                            & pd.DataFrame(
                                rng.random(sg0.shape) < share, index=sg0.index, columns=sg0.columns
                            )
                        )[1][keep]
                    )[2]
                )
            t = ro.paired_t(n[keep], res["BASE"][0][keep], months)
            ok = [
                nk >= res["BASE"][3] + 0.15,
                nc >= res["BASE"][1] - 0.03,
                sum(y > b for y, b in zip(yrs, res["BASE"][4], strict=True)) >= 3,
                nk > max(pk),
            ]
            verdict = "FAIL" if not all(ok) else ("EDGE" if abs(t) >= 3.5 else "LEAD")
            print(
                f"{line}  {t:>+9.2f}  {min(pk):.2f}/{float(np.median(pk)):.2f}/{max(pk):.2f}  {sum(nk > p for p in pk)}/{SEEDS}   -> {verdict} (keeps {100 * share:.0f}% of entry days; Calmar+.15 {ok[0]}, CAGR {ok[1]}, years {ok[2]}, placebos {ok[3]})",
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
