# ruff: noqa: E501, E741
"""ALL our strategies on the WEEKLY timeframe (2026-11-21, owner: "can you run all strategies on week timeframe?"). RESEARCH ONLY, development data only (before the holdout).

Weekly candles (open of the first session, high, low, close of the last session, summed volume; week ends Friday or the last session before it). Decisions are made at a WEEKLY close and filled at the next week's open (first session open).
Every rule keeps its HORIZON, with day-lengths turned into weeks (divided by 5): EMA50d -> EMA10w, SMA50/100/150/200d -> 10/20/30/40w, 252-session high -> 52w, 126-session return -> 26w, 20-session breakout -> 4w, 12-1 momentum -> close[t-4w]/close[t-52w]-1,
RSI5d -> RSI3w, RSI14d -> RSI5w, volume 20d mean -> 4w, cooldown 20 sessions -> 4 weeks. The patient exit becomes: ONE weekly close under EMA10w, or a close under (highest high of 4 weeks - 3 x weekly ATR3) [3 x a weekly ATR is about 4 x a daily one]. These are SCALED EQUIVALENTS, not the daily rules.
(The other reading, the same numbers on weekly bars, would need 200 weeks of history for the 200-day average: the panel has about 330 weeks.)
STRATEGIES: BRK (fresh 4w-high breakout, frozen idea), RIDE (strong + breakout), PULL (dip in a strong uptrend), MOM_RANK / MOM_DMA (top 20% 12-1 momentum above the 20w average; sell below the median rank / under the 20w average), MINER (Minervini 7 of 8), GOLD_DC / GOLD_PAT (10w over 40w cross within 2 weeks), EDGE (trend + RSI 45-65 + volume), GOLDV4 (the owner's TRY_GOLDEN_CROSS_V4 in weeks).
TWO VIEWS, both against the same controls as before: (1) BROAD: every stock the rules hold among the 1000 most traded stocks (4-week average turnover), equal weight, excess over the equal-weight basket with a 90% block-bootstrap interval (4-week blocks); (2) SLOTS: 15 slots, strongest first (26-week return; 12-1 for momentum),
with STUDY_DRAWS (default 40) random-selection draws using the same exit; HAS AN EDGE if its Calmar beats the draws' 95th percentile AND its net CAGR beats the basket. Cost: the DB round trip (0.40%) at entry. Annualised with 52 weeks. usage: study_weekly_all.py [--db URL]"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from study_common import BARS, Costs, describe, flat_cost  # noqa: E402,I001

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
LOCK = json.loads(
    (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
)
END = LOCK["holdout_start"]  # the holdout is never read
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND ts >= '2018-12-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
    mr = conn.execute(
        "SELECT day, trend FROM market_regime_daily WHERE day < %s", (END,)
    ).fetchall()
    print(describe(Costs(conn)))
d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
O, H, L, C, V = (
    d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
)
T, S = C.shape
idx = pd.DatetimeIndex(C.index)


import multiprocessing as mp  # noqa: E402

idx_d = pd.DatetimeIndex(C.index)
for _df in (O, H, L, C, V):
    _df.index = pd.to_datetime(_df.index)
agg = lambda df, f: getattr(df.resample("W-FRI"), f)()  # noqa: E731
Ow, Hw, Lw, Cw, Vw = agg(O, "first"), agg(H, "max"), agg(L, "min"), agg(C, "last"), agg(V, "sum")
keep_rows = Cw.notna().any(axis=1)
Ow, Hw, Lw, Cw, Vw = (x[keep_rows] for x in (Ow, Hw, Lw, Cw, Vw))
idx = pd.DatetimeIndex(Cw.index)
YR = np.asarray(idx.year)
COST = flat_cost()
TV = (Cw * Vw).rolling(4, min_periods=3).mean() / 1e7
ready = Cw.notna().cumsum() >= 52
ELIG = ((TV.rank(axis=1, ascending=False) <= 1000) & (TV >= 1.0) & ready).to_numpy()
o, c = Ow.to_numpy(float), Cw.to_numpy(float)
T, S = c.shape
print(
    f"{T} weekly bars x {S} stocks to {idx[-1].date()}; eligible per week (1000 most traded): mean {ELIG.sum(axis=1)[YR >= 2020].mean():.0f}; cost {100 * COST:.2f}% a round trip"
)

C_, H_, L_, V_ = Cw, Hw, Lw, Vw
pc = C_.shift(1)
ema10 = C_.ewm(span=10, adjust=False).mean()
sma = {n: C_.rolling(n).mean() for n in (10, 20, 30, 40)}
ret26 = C_.pct_change(26).where(ELIG)
rs26 = ret26.rank(axis=1, pct=True)
up = (C_ > ema10) & (ema10 > ema10.shift(2) * 1.005)
near = C_ >= 0.90 * C_.rolling(52).max()
strong = up & near & (rs26 >= 0.80)
tr_ = np.maximum(H_ - L_, np.maximum((H_ - pc).abs(), (L_ - pc).abs()))
atr3 = tr_.ewm(alpha=1 / 3, adjust=False, min_periods=3).mean()
hh4 = H_.rolling(4).max()
PAT = (C_ < ema10) | (C_ <= hh4 - 3 * atr3)
COOL = PAT.rolling(4, min_periods=1).max().astype(bool)
brk = C_ > pc.rolling(4).max()
d_ = C_.diff()


def rsi(n):
    g, l_ = (
        d_.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(),
        (-d_.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean(),
    )
    return 100 - 100 / (1 + g / l_.replace(0, np.nan))


rsi3, rsi5 = rsi(3), rsi(5)
mom = (C_.shift(4) / C_.shift(52) - 1).where(ELIG)
momr = mom.rank(axis=1, pct=True)
momsig = (momr >= 0.80) & (C_ > sma[20])
cross = (sma[10] > sma[40]) & (sma[10].shift(1) <= sma[40].shift(1))
gold = (sma[10] > sma[40]) & (cross.astype(int).rolling(2).max() > 0)
dcross = (sma[10] < sma[40]) & sma[40].notna()
lowc, highc = C_.rolling(52).min(), C_.rolling(52).max()
rsline = C_.div((1 + C_.pct_change().where(ELIG).mean(axis=1).fillna(0)).cumprod(), axis=0)
crit = [
    (C_ > sma[30]) & (C_ > sma[40]),
    sma[30] > sma[40],
    sma[40] > sma[40].shift(4),
    (sma[10] > sma[30]) & (sma[30] > sma[40]),
    C_ > sma[10],
    C_ >= 1.30 * lowc,
    C_ >= 0.75 * highc,
    rsline > rsline.shift(13),
]
miner = sum(x.astype(int) for x in crit) >= 7
edge = (
    (C_ > sma[10]) & (sma[10] > sma[40]) & (rsi5 >= 45) & (rsi5 <= 65) & (V_ > V_.rolling(4).mean())
)
goldv4 = ((sma[10] / sma[40] - 1) >= 0.02) & (C_ > sma[40]) & (C_.pct_change(24) > 0)
N_ = lambda x: x.to_numpy(bool)  # noqa: E731
E = ELIG
COOLN = N_(COOL)
STRATS = {  # name: (entry, exit, exit kind)
    "BRK": (E & N_(brk) & ~COOLN, N_(PAT), "PAT"),
    "RIDE": (E & N_(brk) & N_(strong) & ~COOLN, N_(PAT), "PAT"),
    "PULL": (E & N_((C_ > sma[40]) & (rsi3 < 30) & strong) & ~COOLN, N_(PAT), "PAT"),
    "MOM_RANK": (E & N_(momsig), E & ~N_(momr >= 0.5) | ~E, "RANK"),
    "MOM_DMA": (E & N_(momsig), N_(C_ < sma[20]), "DMA"),
    "MINER": (E & N_(miner) & ~COOLN, N_(PAT), "PAT"),
    "GOLD_DC": (E & N_(gold), N_(dcross), "DC"),
    "GOLD_PAT": (E & N_(gold) & ~COOLN, N_(PAT), "PAT"),
    "EDGE": (E & N_(edge) & ~COOLN, N_(PAT), "PAT"),
    "GOLDV4": (E & N_(goldv4), N_((C_ / sma[40] - 1) <= -0.02), "V4"),
}  # fmt: skip
ORDERS = {
    "MOM_RANK": -np.nan_to_num(mom.to_numpy(float), nan=-9.0),
    "MOM_DMA": -np.nan_to_num(mom.to_numpy(float), nan=-9.0),
}
ORD26 = -np.nan_to_num(ret26.to_numpy(float), nan=-9.0)
EXITK = {
    "PAT": N_(PAT),
    "RANK": E & ~N_(momr >= 0.5) | ~E,
    "DMA": N_(C_ < sma[20]),
    "DC": N_(dcross),
    "V4": N_((C_ / sma[40] - 1) <= -0.02),
}


def state(entry, exit_):
    ev = np.where(exit_, 0.0, np.where(entry, 1.0, np.nan))
    pos = pd.DataFrame(ev).ffill().fillna(0.0).to_numpy().copy()
    pos[~np.isfinite(c)] = 0.0
    return pos


def run(entry, exit_):
    pos = state(entry, exit_)
    r, kept = np.zeros(T), np.zeros(T)
    for t in range(2, T):
        held_in, was = pos[t - 1] == 1, pos[t - 2] == 1
        new, sold = held_in & ~was, (~held_in) & was
        with np.errstate(all="ignore"):
            rr = np.where(
                new,
                c[t] / o[t] - 1,
                np.where(
                    held_in & was, c[t] / c[t - 1] - 1, np.where(sold, o[t] / c[t - 1] - 1, np.nan)
                ),
            )
        ok = np.isfinite(rr)
        k = int(ok.sum())
        if k:
            r[t] = (rr[ok].sum() - COST * int((new & ok).sum())) / k
            kept[t] = int((held_in & ok).sum())
    return r, kept


def block_ci(x, blk=4, nres=1000, seed=3):
    rng = np.random.default_rng(seed)
    n = len(x)
    nb = -(-n // blk)
    out = np.empty(nres)
    for i in range(nres):
        ids = (rng.integers(0, n - blk + 1, nb)[:, None] + np.arange(blk)).ravel()[:n]
        out[i] = 52 * x[ids].mean()
    return float(np.quantile(out, 0.05)), float(np.quantile(out, 0.95))


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (52 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


with np.errstate(all="ignore"):
    bret = np.nan_to_num(np.nanmean(np.where(E[1:], c[1:] / c[:-1] - 1, np.nan), axis=1))
BASKET = np.r_[0.0, bret]
K = YR >= 2020
bc, bd, bk = stats(BASKET[K])
print(
    f"basket (equal weight, weekly rebalanced, 1000 most traded): CAGR {100 * bc:.1f}% DD {100 * bd:.1f}% Calmar {bk:.2f}"
)
print("\n=== VIEW 1: BROAD (every stock the rules hold)")
print(
    f"{'strategy':<10}{'avg held':>9}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}{'excess/yr':>11}{'90% interval':>20}{'yrs>0':>7}  verdict"
)
for nme, (en, ex, _) in STRATS.items():
    r, kept = run(en, ex)
    exc = (r - BASKET)[K]
    lo, hi = block_ci(exc)
    cg, dd, ca = stats(r[K])
    yrs = sum((r - BASKET)[YR == y].mean() > 0 for y in range(2020, 2025))
    print(
        f"{nme:<10}{kept[K].mean():>9.0f}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}{100 * 52 * exc.mean():>10.1f}%   [{100 * lo:+.1f}, {100 * hi:+.1f}]{yrs:>5}/5  {'HAS AN EDGE' if lo > 0 and yrs >= 4 else 'no evidence'}"
    )

NS = 15


def slots(entry, exit_, order, seed):
    keys = np.random.default_rng(seed).random((T, S)) if order is None else None
    ret, buys = np.zeros(T), 0
    held, sell, buy = set(), set(), []
    for t in range(1, T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - COST
            held.add(s)
            buys += 1
        ret[t] = r / NS
        sell = {s for s in held if exit_[t, s]}
        cand = np.flatnonzero(entry[t])
        cand = (
            cand[np.argsort(keys[t, cand], kind="stable")]
            if order is None
            else cand[np.argsort(order[t, cand], kind="stable")]
        )
        free = NS - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret, buys


def work(a):
    kind, seed = a
    if kind == "FIX":
        nme = seed
        en, ex, ek = STRATS[nme]
        return slots(en, ex, ORDERS.get(nme, ORD26), 0)
    ek, sd = kind, seed
    entry = E & ~COOLN if ek == "PAT" else E
    return slots(entry, EXITK[ek], None, sd)


DRAWS = int(os.environ.get("STUDY_DRAWS", "40"))
print("\n=== VIEW 2: 15 SLOTS (strongest first) vs random selection with the same exit")
with mp.get_context("fork").Pool(3) as pool:
    fx = dict(zip(STRATS, pool.map(work, [("FIX", n) for n in STRATS], chunksize=1), strict=True))
    rnd = {ek: pool.map(work, [(ek, 100 + i) for i in range(DRAWS)], chunksize=4) for ek in EXITK}
q95 = {ek: float(np.quantile([stats(x[0][K])[2] for x in v], 0.95)) for ek, v in rnd.items()}
med = {ek: float(np.median([stats(x[0][K])[2] for x in v])) for ek, v in rnd.items()}
print(
    f"{'strategy':<10}{'buys':>6}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}   random same exit: Calmar median / 95th   verdict"
)
for nme, (r, buys) in fx.items():
    ek = STRATS[nme][2]
    cg, dd, ca = stats(r[K])
    ok = ca > q95[ek] and cg > bc
    print(
        f"{nme:<10}{buys:>6}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}   {med[ek]:>14.2f} / {q95[ek]:.2f}   {'HAS AN EDGE' if ok else 'no evidence'}"
    )
