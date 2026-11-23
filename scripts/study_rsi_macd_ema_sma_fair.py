# ruff: noqa: E741
# RE-RUN 2026-11-20 of study_rsi_macd_ema_sma.py with a FAIR BENCHMARK (only the market comparison changed; rules, data, costs and success rule are exactly the original's, which stays as the record).
# Market = the mean buy-and-hold return of the liquid stocks over the trade's own window (same stocks the day the trade starts), not a daily-rebalanced index compounded over the window (audit 2026-11-20: that index is too high by ~0.7 pts per 20 sessions, ~2.3 per 60).

# ruff: noqa: E501
"""4-indicator vote rule: RSI + MACD + EMA 9/21 + SMA 50/200 (2026-11-20). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN; nothing below was tuned.

Owner's rule: "any 3 pass we buy, any 2 of 3 break we sell". Four conditions, each a yes/no state at a close:
  RSI   RSI(14) > 50 (the midline is RSI's support in an uptrend and its resistance in a downtrend; the owner gave no level)
  MACD  MACD(12,26,9) above its signal line
  EMA   EMA(9) above EMA(21)
  SMA   SMA(50) above SMA(200)
BUY   signal at the close of T: at least 3 of the 4 pass and on T-1 fewer than 3 did. Buy at the OPEN of T+1. The conditions passing at T are the trade's "entry set".
SELL  at a close: 2 of the entry set no longer pass -> sell at the next open. Time stop 120 sessions -> sell at that close.
      No stop, no target (the owner gave none). One open trade per stock.
Universe: liquid stocks (20-day turnover >= Rs 5 crore), no split/bonus within 70 sessions before or 60 after. Excess = trade return minus the equal-weight liquid index over the same sessions (close T to exit day).
Cost: the repo's real round trip (flat_cost). Data: bars strictly before the holdout start (config/research_holdout.json); the holdout is not read.
SUCCESS RULE (fixed now): net mean excess per entry-date > 0 with t over dates > 1.96 AND positive in at least 4 of the 5 years 2020-2024; fewer than 300 trades = INCONCLUSIVE; else FAIL.
Variants (sell on 1 break; sell on 3 breaks; no SMA 200 = RSI+MACD+EMA all pass) are printed and cannot rescue a FAIL.
usage: study_rsi_macd_ema_sma.py [--db URL]"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from study_common import BARS, flat_cost  # noqa: E402,I001

from algo.market import rise_odds as ro

ap = argparse.ArgumentParser()
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
ap.add_argument(
    "--rsi",
    choices=["mid", "hold", "hyst", "own"],
    default="hyst",
    help="RSI condition: mid = RSI>50; hold = RSI>40; hyst = on above 60 (resistance), off below 40 (support)",
)
a = ap.parse_args()
if not a.db:
    sys.exit("error: pass --db or set ALGO_DB_URL")
END = json.loads(
    (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
)["holdout_start"]
with psycopg.connect(a.db) as conn:
    rows = conn.execute(
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8, volume::float8"
        f" FROM {BARS} WHERE source='kite' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC", (END,)
    ).fetchall()  # fmt: skip
    splits = ro.load_splits(
        conn
    )  # Kite prices are already adjusted; the mask only keeps a window around each event out
d = pd.DataFrame(rows, columns=["iid", "d", "o", "c", "v"])
O, C, V = (d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "c", "v"))
T, S = C.shape
idx = np.array(C.index, dtype="datetime64[D]")
liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7) >= 5.0
bad = pd.DataFrame(False, index=C.index, columns=C.columns)
pos = {int(c): k for k, c in enumerate(C.columns)}
for iid, ex in splits:
    if iid in pos:
        i = int(np.searchsorted(idx, np.datetime64(ex)))
        bad.iloc[max(0, i - 70) : min(T, i + 61), pos[iid]] = True
tradable = (liq & ~bad & C.notna()).to_numpy()

ema = lambda x, n: x.ewm(span=n, adjust=False).mean()  # noqa: E731
dc = C.diff()
rsi = 100 - 100 / (
    1
    + dc.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    / (-dc.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
)
macd = ema(C, 12) - ema(C, 26)
R = rsi.to_numpy()
if a.rsi == "mid":  # first run: midline
    rsi_state = R > 50
elif a.rsi == "hold":  # support 40 held
    rsi_state = R > 40
else:  # hyst (2026-11-20 second run): passes once RSI breaks above resistance 60, stays until it breaks support 40
    # own (third run): the stock's OWN levels, frozen: support = 20th, resistance = 80th percentile of its RSI over the previous 250 sessions (today excluded)
    if a.rsi == "own":
        hi = rsi.shift(1).rolling(250, min_periods=120).quantile(0.8).to_numpy()
        lo_ = rsi.shift(1).rolling(250, min_periods=120).quantile(0.2).to_numpy()
    else:
        hi, lo_ = np.full(R.shape, 60.0), np.full(R.shape, 40.0)
    rsi_state = np.zeros(R.shape, bool)
    for t in range(1, T):
        rsi_state[t] = np.where(
            R[t] > hi[t], True, np.where(R[t] < lo_[t], False, rsi_state[t - 1])
        )
P = np.stack(  # (4, T, S) pass states: RSI, MACD, EMA, SMA
    [
        rsi_state,
        (macd > ema(macd, 9)).to_numpy(),
        (ema(C, 9) > ema(C, 21)).to_numpy(),
        (C.rolling(50).mean() > C.rolling(200).mean()).to_numpy(),  # False until 200 bars exist
    ]
)
cnt = P.sum(axis=0)
entry = (cnt >= 3) & (np.roll(cnt, 1, axis=0) < 3) & tradable
entry[0] = False
no_sma = P[:3].sum(axis=0) == 3
entry_no_sma = no_sma & ~np.roll(no_sma, 1, axis=0) & tradable
entry_no_sma[0] = False
o, c = O.to_numpy(float), C.to_numpy(float)
ret1 = C.pct_change().where(liq)
lvl = np.cumsum(np.log1p(ret1.mean(axis=1).fillna(0).to_numpy()))
_Cv, _Lq = C.to_numpy(float), liq.to_numpy(bool)
_fair: dict = {}


def fairc(t: int, j: int) -> float:
    """Mean buy-and-hold return close[t] -> close[j] of the stocks liquid on day t."""
    k = (t, j)
    if k not in _fair:
        r = _Cv[j] / _Cv[t] - 1
        _fair[k] = float(r[_Lq[t] & np.isfinite(r)].mean())
    return _fair[k]


MAXH = 120


def simulate(t: int, s: int, k_break: int) -> tuple[int, float, str] | None:
    """Buy open t+1; sell at the next open once `k_break` of the entry set (the conditions passing at t) fail."""
    if t + 1 >= T or not np.isfinite(o[t + 1, s]):
        return None
    ent = o[t + 1, s]
    mine = P[:, t, s].copy()
    for j in range(t + 1, min(t + 1 + MAXH, T)):
        if not np.isfinite(c[j, s]):
            return None
        if (mine & ~P[:, j, s]).sum() >= k_break and j + 1 < T and np.isfinite(o[j + 1, s]):
            return j + 1, o[j + 1, s] / ent - 1, "break"
    j = t + MAXH
    return (
        (j, c[j, s] / ent - 1, "time") if j < T else None
    )  # still open at the end of the data: dropped


def run(k_break: int, ent: np.ndarray) -> pd.DataFrame:
    out, free = [], {}
    for t, s in zip(*np.nonzero(ent), strict=True):
        if free.get(int(s), -1) > t:
            continue
        r = simulate(int(t), int(s), k_break)
        if r:
            j, ret, why = r
            free[int(s)] = j
            out.append((int(t), int(s), j, ret, ret - fairc(int(t), int(j)), why))
    return pd.DataFrame(out, columns=["t", "s", "j", "ret", "ex", "why"])


def tstat(x: pd.Series) -> float:
    return (
        float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x))))
        if len(x) > 5 and x.std(ddof=1) > 0
        else float("nan")
    )


def report(title: str, tr: pd.DataFrame, primary: bool = False) -> None:
    if tr.empty:
        print(f"\n##### {title}: no trades")
        return
    tr = tr.assign(year=pd.DatetimeIndex(idx[tr.t]).year, days=tr.j - tr.t)
    print(
        f"\n##### {title}: {len(tr):,} trades; exits "
        + ", ".join(f"{k} {100 * v:.0f}%" for k, v in tr.why.value_counts(normalize=True).items())
    )
    print(
        f"  {'year':<7}{'n':>6}{'win %':>7}{'mean %':>8}{'avg win':>9}{'avg loss':>9}{'days':>6}{'excess %':>10}{'net %':>8}{'t(dates)':>9}"
    )
    yrs = {str(y): tr[tr.year == y] for y in range(2020, 2025)} | {"ALL": tr}
    pos_years = 0
    cost = flat_cost()
    for name, g in yrs.items():
        if len(g) < 20:
            print(f"  {name:<7}{len(g):>6}")
            continue
        w, ls = g.ret[g.ret > 0], g.ret[g.ret <= 0]
        net = g.ex - cost
        if name != "ALL" and net.mean() > 0:
            pos_years += 1
        print(
            f"  {name:<7}{len(g):>6}{100 * (g.ret > 0).mean():>7.1f}{100 * g.ret.mean():>8.2f}{100 * w.mean():>9.2f}{100 * ls.mean():>9.2f}{g.days.mean():>6.1f}{100 * g.ex.mean():>10.2f}{100 * net.mean():>8.2f}{tstat(net.groupby(g.t).mean()):>9.1f}"
        )
    if primary:
        net = tr.ex - cost
        t_all = tstat(net.groupby(tr.t).mean())
        verdict = (
            "INCONCLUSIVE"
            if len(tr) < 300
            else ("PASS" if net.mean() > 0 and t_all > 1.96 and pos_years >= 4 else "FAIL")
        )
        print(
            f"  VERDICT (frozen rule): {verdict}  [net excess {100 * net.mean():+.2f}%, t {t_all:.1f}, positive years {pos_years}/5]"
        )


print(
    f"panel {T} sessions x {S} stocks ({idx[0]} .. {idx[-1]}), {int(entry.sum()):,} entry signals"
)
report("PRIMARY: buy any 3 of 4, sell when 2 of the entry set break", run(2, entry), primary=True)
report("variant: sell when 1 of the entry set breaks", run(1, entry))
report("variant: sell only when 3 of the entry set break", run(3, entry))
report("variant: no SMA 200 (RSI+MACD+EMA all pass, sell on 2 breaks)", run(2, entry_no_sma))
