# ruff: noqa: E501, E731, E741
"""Five market behaviours, each tested alone (spec section 15). RESEARCH ONLY, dev data only (bars before 2025-01-01; the protected holdout is not read).

Behaviours (signal at the close of day t, all inputs causal): FAILED_BO reversal, ABN_VOL continuation, VOL_CON contraction/expansion, SECTOR_LEAD persistence, ORB opening-range expansion.
Each has ablation variants (a condition added or removed at a time). Fresh breakout / relative strength already exist (breakout ride, momentum studies) and are not repeated.
Trade: buy (or short for side=-1) the NEXT open, exit h sessions later (h = 1, 3, 5) at the open. Cost: DB charges + slippage at the stock's 20-day turnover (shorts use the same cost: an
approximation, real shorting needs futures). Liquid universe only (20d turnover >= Rs 5 cr, outside corporate-action windows).
Benchmark: the same-day equal-weight mean forward return of every liquid stock (time-matched), so market drift and market days cancel. excess = side * (fwd - bench); net = excess - cost.
Test: one-sided, mean per signal DATE (many same-day signals count once) with Newey-West (lag 20) standard error; Benjamini-Hochberg across ALL variants x horizons.
LEAD = BH q < 0.05 and net > 0 (not a pass: the holdout is untouched). yrs+ = dev years with positive net date-mean.
Ceilings: ORB is a DAILY proxy (gap + close position in range; true opening range needs the 1m bars); sector = latest Nifty 500 industry (hindsight membership, Nifty 500 stocks only).
usage: study_behaviours.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
FIRST, END = "2019-11-01", "2025-01-01"
HORIZONS = (1, 3, 5)
ND = NormalDist()
np.seterr(all="ignore")
import warnings  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)


def _prev(m: np.ndarray, k: int = 1) -> np.ndarray:
    """m shifted down k rows, False at the top."""
    out = np.zeros_like(m)
    out[k:] = m[:-k]
    return out


def signals(O, H, L, C, V, sec: np.ndarray) -> dict[str, tuple[int, np.ndarray]]:  # type: ignore[no-untyped-def]
    """name -> (side, bool matrix (T,S)). Row t uses data up to and including t only. sec = sector id per column (-1 = none)."""
    rng = H - L
    prev_hi = H.shift(1).rolling(20, min_periods=20).max()
    rvol = V / V.shift(1).rolling(20, min_periods=15).mean()
    ret20, ret60 = C / C.shift(20) - 1, C / C.shift(60) - 1
    atr20 = rng.rolling(20, min_periods=15).mean()
    contr = (rng.rolling(5).mean() / atr20) < 0.6
    gap = O / C.shift(1) - 1
    pos = (C - L) / rng.where(rng > 0)
    b = lambda df: df.to_numpy(bool, na_value=False)

    def sector_mean(
        r: pd.DataFrame,
    ) -> np.ndarray:  # (T,S): each stock's sector mean (NaN without sector)
        out = np.full(r.shape, np.nan)
        for s in np.unique(sec[sec >= 0]):
            out[:, sec == s] = r.loc[:, sec == s].mean(axis=1).to_numpy()[:, None]
        return out

    s20, s60 = sector_mean(ret20), sector_mean(ret60)
    top3 = np.zeros(C.shape, bool)  # sector is one of the 3 best by 60-day return that day
    ids = [s for s in np.unique(sec) if s >= 0]
    sr = pd.DataFrame({s: s60[:, np.nonzero(sec == s)[0][0]] for s in ids}).rank(
        axis=1, ascending=False
    )
    for s in ids:
        top3[:, sec == s] = (sr[s].to_numpy() <= 3)[:, None]
    mkt = ret20.median(axis=1).to_numpy()[:, None]
    weak = np.broadcast_to(mkt < 0, C.shape)
    sec_weak = np.nan_to_num(s20 - mkt, nan=1.0) < 0
    failed = b((H > prev_hi) & (C < prev_hi))  # traded above the 20-day high, closed back below it
    hv, av = b(rvol > 1.5), b(rvol > 3)
    up, strong = b(C > C.shift(1)), b(pos >= 0.75)
    exp_ = _prev(b(contr)) & b(
        rng > 1.5 * atr20.shift(1)
    )  # range explodes right after a contraction day
    orb_up = b(gap > 0.01) & strong
    orb_dn = b(gap < -0.01) & b(pos <= 0.25)
    lead = top3
    r20, s20f = ret20.to_numpy(float), s20
    return {
        "FAILED_BO base (short)": (-1, failed),
        "FAILED_BO +high volume": (-1, failed & hv),
        "FAILED_BO +weak market": (-1, failed & weak),
        "FAILED_BO +weak sector": (-1, failed & sec_weak),
        "ABN_VOL up-day": (1, av & up),
        "ABN_VOL up-day +strong close": (1, av & up & strong),
        "ABN_VOL down-day (short)": (-1, av & ~up),
        "VOL_CON contraction": (1, b(contr)),
        "VOL_CON expansion up": (1, exp_ & b(C > O)),
        "VOL_CON expansion down (short)": (-1, exp_ & b(C < O)),
        "SECTOR_LEAD top-3 sectors": (1, lead),
        "SECTOR_LEAD +stock beats sector": (1, lead & (r20 > s20f)),
        "SECTOR_LEAD +stock lags sector": (1, lead & (r20 <= s20f)),
        "ORB gap-up held": (1, orb_up),
        "ORB gap-up held +high volume": (1, orb_up & hv),
        "ORB gap-down held (short)": (-1, orb_dn),
    }


def nw_mean_p(x: np.ndarray, lag: int = 20) -> tuple[float, float]:
    """Mean of x and its one-sided p (mean > 0) with a Bartlett/Newey-West standard error."""
    n, m = len(x), float(np.mean(x))
    if n < 30:
        return m, 1.0
    e = x - m
    v = float(e @ e) / n
    for k in range(1, min(lag, n - 1) + 1):
        v += 2 * (1 - k / (lag + 1)) * float(e[k:] @ e[:-k]) / n
    return m, 1 - ND.cdf(m / np.sqrt(max(v, 1e-18) / n))


def bh_q(p: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg adjusted q-values."""
    n, o = len(p), np.argsort(p)
    q = np.minimum.accumulate((p[o] * n / np.arange(1, n + 1))[::-1])[::-1]
    out = np.empty(n)
    out[o] = np.minimum(q, 1)
    return out


def evaluate(
    sigs: dict, o: np.ndarray, liquid: np.ndarray, r0: int, idx: np.ndarray, cost_fn
) -> list[dict]:  # type: ignore[no-untyped-def]
    """One row per (variant, horizon). cost_fn(t, j, eo, xo) -> round-trip cost fractions."""
    T = o.shape[0]
    rows = []
    for h in HORIZONS:
        fwd = np.full(o.shape, np.nan)
        fwd[: T - 1 - h] = o[1 + h :] / o[1 : T - h] - 1  # buy open t+1, sell open t+1+h
        fwd[~np.isfinite(fwd)] = np.nan
        bench = np.nanmean(np.where(liquid, fwd, np.nan), axis=1)
        for name, (side, m) in sigs.items():
            mm = m & liquid & np.isfinite(fwd)
            mm[:r0] = False
            t, j = np.nonzero(mm)
            if len(t) == 0:
                rows.append(
                    dict(name=name, h=h, n=0, dates=0, ex=np.nan, net=np.nan, p=1.0, yrs="-")
                )
                continue
            ex = side * (fwd[t, j] - bench[t])
            net = ex - cost_fn(t, j, t + 1, t + 1 + h)
            dn = pd.Series(net).groupby(t).mean()
            _, p = nw_mean_p(dn.to_numpy())
            yr = (
                pd.Series(dn.to_numpy(), index=pd.DatetimeIndex(idx[dn.index.to_numpy()]).year)
                .groupby(level=0)
                .mean()
            )
            rows.append(
                dict(
                    name=name,
                    h=h,
                    n=len(t),
                    dates=len(dn),
                    ex=float(ex.mean()),
                    net=float(net.mean()),
                    p=p,
                    yrs=f"{int((yr > 0).sum())}/{len(yr)}",
                )
            )
    q = bh_q(np.array([r["p"] for r in rows]))
    for r, qq in zip(rows, q, strict=True):
        r["q"] = float(qq)
        r["lead"] = bool(qq < 0.05 and r["n"] > 0 and r["net"] > 0)
    return rows


def report(rows: list[dict]) -> None:
    print(
        f"{'variant':34s} {'h':>2s} {'events':>8s} {'dates':>6s} {'excess%':>8s} {'net%':>7s} {'p':>7s} {'BH q':>7s} {'yrs+':>5s}  verdict"
    )
    for r in rows:
        print(
            f"{r['name']:34s} {r['h']:2d} {r['n']:8d} {r['dates']:6d} {100 * r['ex']:8.3f} {100 * r['net']:7.3f} {r['p']:7.4f} {r['q']:7.4f} {r['yrs']:>5s}  {'LEAD' if r['lead'] else 'no'}"
        )
    print(
        f"\n{sum(r['lead'] for r in rows)} LEAD of {len(rows)} tests (BH across all). Ablation read: compare a variant's excess with its base row at the same h."
    )


def selftest() -> None:
    rng = np.random.default_rng(3)
    T, S = 320, 12
    C = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (T, S)), axis=0)))
    O = C.shift(1).fillna(C) * (1 + rng.normal(0, 0.005, (T, S)))
    H, L = np.maximum(O, C) * 1.01, np.minimum(O, C) * 0.99
    V = pd.DataFrame(rng.lognormal(10, 0.5, (T, S)))
    sec = np.array([0, 0, 0, 1, 1, 1, 2, 2, 2, 3, 3, -1])
    full = signals(O, H, L, C, V, sec)
    for t in (
        200,
        260,
        319,
    ):  # no look-ahead: a truncated panel gives the same signals on its last row
        cut = signals(*(x.iloc[: t + 1] for x in (O, H, L, C, V)), sec)
        for k in full:
            assert (cut[k][1][t] == full[k][1][t]).all(), (k, t)
    assert sum(int(m.sum()) for _, m in full.values()) > 0, "no signals fired"
    assert np.allclose(
        bh_q(np.array([0.001, 0.04, 0.2, 0.9])), [0.004, 0.08, 0.2667, 0.9], atol=1e-3
    )
    liquid = np.ones((T, S), bool)
    idx = pd.bdate_range("2020-01-01", periods=T).values.astype("datetime64[D]")
    zero = lambda t, j, eo, xo: np.zeros(len(t))
    for r in evaluate(
        full, np.full((T, S), 100.0), liquid, 0, idx, zero
    ):  # flat world: excess exactly 0
        assert r["n"] == 0 or abs(r["ex"]) < 1e-12, r
    # planted edge: flagged stocks (cols 0-3) open 5% higher on every 5th day's t+1+h, rest random -> strongly positive, a LEAD
    o = O.to_numpy(float).copy()
    flag = np.zeros((T, S), bool)
    flag[40:300:3, :4] = True
    for t in range(40, 300, 3):
        o[t + 2, :4] *= 1.05  # exit open at h=1 is t+2: the entry (t+1) -> exit (t+2) jump
    rows = evaluate({"plant": (1, flag)}, o, liquid, 0, idx, zero)
    h1 = next(r for r in rows if r["h"] == 1)
    assert h1["ex"] > 0.03 and h1["lead"], h1
    print("selftest ok: signals causal, BH values, flat-world excess 0, planted edge flagged LEAD")


def main(db: str) -> None:
    import psycopg
    import study_common as sc
    from study_common import BARS, Costs

    from algo.research import next_session_features as ns

    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (END,),
        ).fetchall()
        acts = conn.execute(
            "SELECT instrument_id, ex_date, kind, amount::float8 FROM corporate_action WHERE ex_date >= '2018-01-01' AND ex_date < %s",
            (END,),
        ).fetchall()
        secs = dict(
            conn.execute(
                "SELECT DISTINCT ON (instrument_id) instrument_id, sector FROM instrument_sector ORDER BY instrument_id, effective_from DESC"
            ).fetchall()
        )
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    d["d"] = pd.to_datetime(d["d"])
    O, H, L, C, V = (d.pivot(index="d", columns="iid", values=k).sort_index() for k in "ohlcv")
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    names = sorted({s for s in secs.values() if s})
    sec = np.array([names.index(secs[c]) if secs.get(c) in names else -1 for c in cols])
    _, bad = ns.corporate_action_masks(C.index.values, cols, acts)
    turn20 = (C * V).rolling(20, min_periods=15).mean()
    liquid = (turn20 / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(C.to_numpy())
    o, tn = O.to_numpy(float), np.nan_to_num(turn20.to_numpy(float), nan=1.0)
    r0 = int(np.searchsorted(idx, np.datetime64(FIRST)))
    print(
        f"panel {len(C)} sessions x {len(cols)} stocks ({int((sec >= 0).sum())} with sector), dev data to {idx[-1]}; {sc.describe(costs)}"
    )
    sigs = signals(O, H, L, C, V, sec)

    def cost_fn(t, j, eo, xo):  # type: ignore[no-untyped-def]
        return sc.vec_round_trip(costs, idx[eo], idx[xo], tn[t, j], tn[t, j])

    report(evaluate(sigs, o, liquid, r0, idx, cost_fn))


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
