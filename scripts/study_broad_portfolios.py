# ruff: noqa: E501, E741
"""ALL our strategies as BROAD portfolios on the 1000 most traded stocks, then layers of confirmation (2026-11-21, owner: "I think I see the issue: check all strategies with 1000 stocks, also we can add some, then further confirmation"). RESEARCH ONLY, development data only.

THE ISSUE (power check, study_power_check.py): a 10-15 stock portfolio over 5 years can only see an edge of rank IC ~0.10; factor-sized edges (0.03-0.04) are invisible. So here every strategy holds EVERY stock its own rules say to hold (no slot limit), equal weight, and is judged against the
equal-weight basket of the same 1000 stocks: the difference is the strategy's selection, with 100s of names under it instead of 10.
UNIVERSE: each day, the 1000 stocks with the highest 20-session average traded value (at least Rs 1 crore), with 252 sessions of history. Dev data only (before the holdout start).
PORTFOLIO: a stock is held from the open after its entry signal until its exit signal's next open; the day's return is the equal-weighted mean of the held stocks' returns (entry at the open, exit at the open); an entry costs the DB round trip (0.40%) divided by the number held that day; cash earns 0 when nothing is held.
BASKET: equal-weight, daily-rebalanced mean of all 1000 (a high bar: the earlier benchmark-rebalance-bias note), no cost.
STAGE 1 strategies (each its own entry and exit; masks as in the earlier studies): BRK (frozen breakout-only + patient exit), RIDE (trend ride v2), PULL (trend pullback v2), MOM_RANK (12-1 momentum top 20% above the 100-day average, sell below the median rank), MOM_DMA (same, sell under the 100-day average), MINER (Minervini 7 of 8 + patient exit),
GOLD_DC (50/200 golden cross within 10 sessions, sell on the death cross), GOLD_PAT, EDGE (Edge-Swing style + patient exit), GOLDV4 (the owner's TRY_GOLDEN_CROSS_V4 rules), RND (control: each eligible stock enters at random with the BRK entry's average daily rate, patient exit).
Per strategy: net CAGR, drawdown, Calmar, average stocks held, annual EXCESS over the basket (mean daily difference x 252), its 90% block-bootstrap interval (20-day blocks, 1000 resamples), years with positive excess. Frozen read: HAS AN EDGE if the excess interval is above 0 AND the excess is positive in >= 4 of 5 years.
STAGE 2 (confirmation layers): the 3 strategies with the highest excess t-stat get up to 3 extra confirmations chosen GREEDILY on 2020-2022 only (the candidate that most raises the excess t-stat, kept only if it raises it by >= 0.3), then the same rule is read on 2023-2024 untouched. Candidates:
C1 close > SMA200, C2 126-session return rank >= 70%, C3 20/60 volume ratio >= 1.2, C4 60-session efficiency ratio >= 0.20, C5 ADX14 >= 20, C6 market not SIDEWAYS/BEAR (regime table), C7 close >= 90% of the 252-session high, C8 63-day volatility below the day's median.
Reported: train and test excess for the base and for the layered signal. A layer that helps in 2020-22 and not in 2023-24 is overfit. usage: study_broad_portfolios.py [--db URL]"""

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


COST = flat_cost()
TV = (C * V).rolling(20, min_periods=15).mean() / 1e7
ready = C.notna().cumsum() >= 252
TOP = TV.rank(axis=1, ascending=False) <= 1000
ELIG = (TOP & (TV >= 1.0) & ready).to_numpy()
YR = np.asarray(idx.year)
o, c, hi, lo_ = (x.to_numpy(float) for x in (O, C, H, L))
T, S = c.shape
print(
    f"panel {T} sessions x {S} stocks; eligible per day (1000 most traded, >= Rs 1 cr): mean {ELIG.sum(axis=1)[YR >= 2020].mean():.0f}; cost {100 * COST:.2f}% a round trip"
)

# ---------- feature masks on the new universe
pc = C.shift(1)
ema50 = C.ewm(span=50, adjust=False).mean()
sma = {n: C.rolling(n).mean() for n in (50, 100, 150, 200)}
ret126 = C.pct_change(126).where(ELIG)
rs126 = ret126.rank(axis=1, pct=True)
up = (C > ema50) & (ema50 > ema50.shift(10) * 1.005)
near = C >= 0.90 * C.rolling(252).max()
strong = up & near & (rs126 >= 0.80)
tr_ = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
atr = tr_.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
top22 = H.rolling(22).max()
PAT = ((C < ema50).rolling(3).sum() == 3) | (C <= top22 - 4 * atr)
COOL = PAT.rolling(20, min_periods=1).max().astype(bool)
brk = C > pc.rolling(20).max()
d_ = C.diff()
g5, l5 = (
    d_.clip(lower=0).ewm(alpha=1 / 5, adjust=False).mean(),
    (-d_.clip(upper=0)).ewm(alpha=1 / 5, adjust=False).mean(),
)
rsi5 = 100 - 100 / (1 + g5 / l5.replace(0, np.nan))
g14, l14 = (
    d_.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(),
    (-d_.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean(),
)
rsi14 = 100 - 100 / (1 + g14 / l14.replace(0, np.nan))
mom = (C.shift(21) / C.shift(252) - 1).where(ELIG)
momr = mom.rank(axis=1, pct=True)
momsig = (momr >= 0.80) & (C > sma[100])
cross = (sma[50] > sma[200]) & (sma[50].shift(1) <= sma[200].shift(1))
gold = (sma[50] > sma[200]) & (cross.astype(int).rolling(10).max() > 0)
dcross = (sma[50] < sma[200]) & sma[200].notna()
lowc, highc = C.rolling(252).min(), C.rolling(252).max()
rsline = C.div((1 + C.pct_change().where(ELIG).mean(axis=1).fillna(0)).cumprod(), axis=0)
crit = [
    (C > sma[150]) & (C > sma[200]),
    sma[150] > sma[200],
    sma[200] > sma[200].shift(21),
    (sma[50] > sma[150]) & (sma[150] > sma[200]),
    C > sma[50],
    C >= 1.30 * lowc,
    C >= 0.75 * highc,
    rsline > rsline.shift(63),
]
miner = sum(x.astype(int) for x in crit) >= 7
edge = (
    (C > sma[50])
    & (sma[50] > sma[200])
    & (rsi14 >= 45)
    & (rsi14 <= 65)
    & (V > V.rolling(20).mean())
)
gap = sma[50] / sma[200] - 1
goldv4 = (gap >= 0.02) & (C > sma[200]) & (C.pct_change(120) > 0)
mr = dict(mr)
reg = np.array([mr.get(x.date() if hasattr(x, "date") else x, "UNKNOWN") for x in C.index])
MKT_OK = ~np.isin(reg, ["SIDEWAYS", "BEAR"])
er = (C - C.shift(60)).abs() / C.diff().abs().rolling(60).sum()
up_m, dn_m = H.diff(), -L.diff()
pdm, mdm = ((up_m > dn_m) & (up_m > 0)) * up_m, ((dn_m > up_m) & (dn_m > 0)) * dn_m
pdi, mdi = (
    100 * pdm.ewm(alpha=1 / 14, adjust=False).mean() / atr,
    100 * mdm.ewm(alpha=1 / 14, adjust=False).mean() / atr,
)
adx = (
    (100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan))
    .ewm(alpha=1 / 14, adjust=False)
    .mean()
)
vol63 = C.pct_change().rolling(63).std()
vol_ok = vol63.le(vol63.where(ELIG).median(axis=1), axis=0)
volratio = V.rolling(20).mean() / V.rolling(60).mean()
N_ = lambda x: x.to_numpy(bool)  # noqa: E731
E = ELIG
STRATS = {  # name: (entry, exit)
    "BRK": (E & N_(brk) & ~N_(COOL), N_(PAT)),
    "RIDE": (E & N_(brk) & N_(strong) & ~N_(COOL), N_(PAT)),
    "PULL": (E & N_((C > sma[200]) & (rsi5 < 30) & strong) & ~N_(COOL), N_(PAT)),
    "MOM_RANK": (E & N_(momsig), E & ~N_(momr >= 0.5) | ~E),
    "MOM_DMA": (E & N_(momsig), N_(C < sma[100])),
    "MINER": (E & N_(miner) & ~N_(COOL), N_(PAT)),
    "GOLD_DC": (E & N_(gold), N_(dcross)),
    "GOLD_PAT": (E & N_(gold) & ~N_(COOL), N_(PAT)),
    "EDGE": (E & N_(edge) & ~N_(COOL), N_(PAT)),
    "GOLDV4": (E & N_(goldv4), N_((C / sma[200] - 1) <= -0.02)),
}  # fmt: skip
rate = STRATS["BRK"][0][YR >= 2020].sum() / max(E[YR >= 2020].sum(), 1)
RNG = np.random.default_rng(11)
STRATS["RND"] = (E & (RNG.random((T, S)) < rate) & ~N_(COOL), N_(PAT))


def state(entry, exit_):
    ev = np.where(exit_, 0.0, np.where(entry, 1.0, np.nan))
    pos = pd.DataFrame(ev).ffill().fillna(0.0).to_numpy().copy()
    pos[~np.isfinite(c)] = 0.0  # a stock with no price is not held
    return pos


def run(entry, exit_):
    """Daily net return series of the equal-weight portfolio of every stock the rules hold, and how many are held."""
    pos = state(entry, exit_)
    r, kept = np.zeros(T), np.zeros(T)
    for t in range(2, T):
        held_in = pos[t - 1] == 1  # decided at the close of t-1: held during t
        was = pos[t - 2] == 1  # held during t-1
        new, sold = (
            held_in & ~was,
            (~held_in) & was,
        )  # new: bought at the open of t; sold: signalled at the close of t-1, sold at the open of t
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


def block_ci(x, blk=20, nres=1000, seed=3):
    rng = np.random.default_rng(seed)
    n = len(x)
    nb = -(-n // blk)
    out = np.empty(nres)
    for i in range(nres):
        ids = (rng.integers(0, n - blk + 1, nb)[:, None] + np.arange(blk)).ravel()[:n]
        out[i] = 252 * x[ids].mean()
    return float(np.quantile(out, 0.05)), float(np.quantile(out, 0.95))


def stats(r):
    eq = np.cumprod(1 + r)
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    cagr = float(eq[-1] ** (252 / max(len(r), 1)) - 1)
    return cagr, dd, cagr / abs(dd) if dd < 0 else float("nan")


with np.errstate(all="ignore"):
    bret = np.nan_to_num(np.nanmean(np.where(E[1:], c[1:] / c[:-1] - 1, np.nan), axis=1))
BASKET = np.r_[0.0, bret]
K = YR >= 2020
TRAIN, TEST = (YR >= 2020) & (YR <= 2022), (YR >= 2023) & (YR <= 2024)
bc, bd, bk = stats(BASKET[K])
print(
    f"basket (equal weight, 1000 most traded): CAGR {100 * bc:.1f}% DD {100 * bd:.1f}% Calmar {bk:.2f}"
)


def tstat(x):
    return (
        float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x))) * 1.0)
        if len(x) > 20 and x.std() > 0
        else 0.0
    )


print(
    f"\n{'strategy':<10}{'avg held':>9}{'net CAGR':>10}{'DD':>8}{'Calmar':>8}{'excess/yr':>11}{'90% interval':>20}{'yrs>0':>7}  verdict"
)
res = {}
for nme, (en, ex) in STRATS.items():
    r, kept = run(en, ex)
    exc = (r - BASKET)[K]
    lo, hi = block_ci(exc)
    cg, dd, ca = stats(r[K])
    yrs = sum((r - BASKET)[YR == y].mean() > 0 for y in range(2020, 2025))
    ok = lo > 0 and yrs >= 4
    res[nme] = (tstat(exc), r)
    print(
        f"{nme:<10}{kept[K].mean():>9.0f}{100 * cg:>9.1f}%{100 * dd:>7.1f}%{ca:>8.2f}{100 * 252 * exc.mean():>10.1f}%   [{100 * lo:+.1f}, {100 * hi:+.1f}]{yrs:>5}/5  {'HAS AN EDGE' if ok else 'no evidence'}"
    )

CONF = {
    "C1 >SMA200": N_(C > sma[200]), "C2 RS126>=70%": N_(rs126 >= 0.70), "C3 volratio>=1.2": N_(volratio >= 1.2), "C4 ER60>=0.2": N_(er >= 0.20),
    "C5 ADX>=20": N_(adx >= 20), "C6 market ok": np.broadcast_to(MKT_OK[:, None], (T, S)), "C7 near high": N_(near), "C8 low vol": N_(vol_ok),
}  # fmt: skip
cands = sorted([n for n in STRATS if n != "RND"], key=lambda n: -res[n][0])[:3]
print(
    "\n=== STAGE 2: greedy confirmations chosen on 2020-22, read on 2023-24 (excess over the basket, % a year; t-stat)"
)
for nme in cands:
    en, ex = STRATS[nme]
    chosen, cur_en = [], en.copy()
    r0, _ = run(cur_en, ex)
    best = tstat((r0 - BASKET)[TRAIN])
    for _ in range(3):
        trial = {}
        for cn, cm in CONF.items():
            if cn in chosen:
                continue
            rr, _ = run(cur_en & cm, ex)
            trial[cn] = (tstat((rr - BASKET)[TRAIN]), rr)
        if not trial:
            break
        cn, (ts, _) = max(trial.items(), key=lambda kv: kv[1][0])
        if ts < best + 0.3:
            break
        chosen.append(cn)
        cur_en = cur_en & CONF[cn]
        best = ts
    rb, kb = run(en, ex)
    rl, kl = run(cur_en, ex)
    f = lambda r_, m: (100 * 252 * (r_ - BASKET)[m].mean(), tstat((r_ - BASKET)[m]))  # noqa: E731
    print(f"\n{nme}: layers chosen on 2020-22: {chosen or 'none'}")
    print(
        f"   base    train {f(rb, TRAIN)[0]:+6.1f}% (t {f(rb, TRAIN)[1]:+.1f})   test {f(rb, TEST)[0]:+6.1f}% (t {f(rb, TEST)[1]:+.1f})   avg held {kb[K].mean():.0f}"
    )
    print(
        f"   layered train {f(rl, TRAIN)[0]:+6.1f}% (t {f(rl, TRAIN)[1]:+.1f})   test {f(rl, TEST)[0]:+6.1f}% (t {f(rl, TEST)[1]:+.1f})   avg held {kl[K].mean():.0f}   -> {'HOLDS OUT' if chosen and f(rl, TEST)[0] > f(rb, TEST)[0] and f(rl, TEST)[1] > f(rb, TEST)[1] else 'no gain out of sample'}"
    )
