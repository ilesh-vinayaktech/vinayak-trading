# ruff: noqa: E501, E731, E741
"""Are FRESH BREAKOUT and 12-1 MOMENTUM two sources of return, or one momentum effect? RESEARCH ONLY, dev data only (before the holdout start in config/research_holdout.json; asserted). FROZEN BEFORE THE FIRST RUN.

Both signals, same universe (liquid: 20d turnover >= Rs 5 cr, 252 sessions of history, outside corporate-action windows), same bars, same engine, same costs.
  BREAKOUT  close above the highest close of the previous 20 sessions (breakout_ride v1 rule: not in the 20-session cooldown, exit on 3 closes under EMA50 or the 4-ATR chandelier, order by 126-session return)
  MOMENTUM  12-1 return (close t-21 / close t-252 - 1); portfolio form = top by score at each month-end, sold the open after a close under the 100-day average (the frozen candidate)
LAYER 1, signal level (no portfolio rules): (a) overlap: P(breakout), P(breakout | momentum in the top 20%), lift, phi; (b) 2x2 forward-return table; (c) per-day cross-sectional regression (Fama-MacBeth) of the
  forward excess return (open t+1 -> open t+1+h, minus the same-day mean of liquid stocks) on B (0/1) and the momentum rank (0..1): B alone, momentum alone, JOINT. Mean of the daily coefficients, Newey-West (lag h) t.
  RETAINED = joint coefficient / alone coefficient: the share of each signal's pay that survives once the other is held fixed (1 = independent, 0 = the same information).
LAYER 2, portfolio level (daily returns, DB costs, next-open fills, idle cash earns 0): breakout N=10 / momentum N=20 (the frozen settings) and matched N=10, N=20. Daily-return correlation, correlation of returns
  in excess of the equal-weight liquid basket, average holdings overlap (Jaccard), SPANNING regressions (breakout on momentum + basket, and the reverse: annualised alpha, Newey-West t), and the 50/50 mix vs each alone.
FROZEN READS (printed separately, then one label; h=20, frozen setting pair):
  SAME ONE EFFECT  if breakout RETAINED < 1/3 or its joint t < 2, AND the spanning alpha of breakout on momentum+basket has |t| < 2.
  INDEPENDENT      if breakout RETAINED >= 2/3 with joint t >= 2, AND that alpha t >= 2, AND the excess-return correlation <= 0.5.
  otherwise PARTLY OVERLAPPING. One development period; descriptive, not a new rule. Forward paper trading is the clean evidence.
RANDOM-ORDER TEST (--random-order DRAWS, frozen before it ran, 2026-11-22): the breakout ride orders candidates by 126-session return, itself a momentum ranking. Here the order is RANDOM (a fresh draw per run) with
  (A) the breakout condition on and (B) NO breakout condition (any eligible stock, same cooldown and exit), N = 10 and 20, DRAWS runs each, plus the frozen ordered run and a 12-1 momentum-ordered run for reference.
  The breakout condition ADDS VALUE if median Sharpe(A) - median Sharpe(B) >= 0.10 AND the 10th percentile of A's Sharpe is above B's median. The ordering matters if the frozen-order Sharpe is above A's 95th percentile.
ORDERED CELLS (--ordered, frozen before it ran, 2026-11-22): breakout (A) vs any eligible stock (B), same cooldown/exit/cost, with the SAME deterministic order in both: 12-1 momentum, and the 126-session return, N = 10 and 20.
  Paired test on the daily return difference A - B (annualised mean, Newey-West lag 20 t). The breakout condition ADDS VALUE in a cell if the difference is > 0 with t >= 2; it is the interaction the random-order test could not see.
usage: study_breakout_vs_momentum.py [--db URL] [--random-order DRAWS | --ordered] | --selftest"""

import argparse
import json
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_momentum_deep import mom12_1

warnings.filterwarnings("ignore", category=RuntimeWarning)
LOCK = json.loads(
    (Path(__file__).resolve().parents[1] / "config/research_holdout.json").read_text()
)
FIRST, N_BO, N_MOM, HORIZONS = "2020-01-01", 10, 20, (5, 20, 60)


def ols_nw(y: np.ndarray, X: np.ndarray, lag: int) -> tuple[np.ndarray, np.ndarray]:
    """OLS coefficients and Newey-West (Bartlett) standard errors."""
    n = len(y)
    XtXi = np.linalg.pinv(X.T @ X)
    b = XtXi @ X.T @ y
    u = X * (y - X @ b)[:, None]
    S = u.T @ u
    for k in range(1, min(lag, n - 1) + 1):
        G = u[k:].T @ u[:-k]
        S += (1 - k / (lag + 1)) * (G + G.T)
    return b, np.sqrt(np.diag(XtXi @ S @ XtXi))


def fm(
    fwd: np.ndarray, elig: np.ndarray, regs: list[np.ndarray], r0: int, lag: int
) -> list[tuple[float, float]]:
    """Fama-MacBeth: per day regress the demeaned forward return on [1, regs...] among eligible stocks; (mean coef, NW t) of each regressor."""
    rows = []
    for t in range(r0, len(fwd)):
        m = elig[t] & np.isfinite(fwd[t]) & np.all([np.isfinite(r[t]) for r in regs], axis=0)
        if m.sum() < 30:
            continue
        y = fwd[t, m] - fwd[t, m].mean()
        X = np.column_stack([np.ones(m.sum())] + [r[t, m].astype(float) for r in regs])
        rows.append(np.linalg.lstsq(X, y, rcond=None)[0][1:])
    a = np.array(rows)
    out = []
    for k in range(a.shape[1]):
        b, se = ols_nw(a[:, k], np.ones((len(a), 1)), lag)
        out.append((float(b[0]), float(b[0] / se[0])))
    return out


def portfolio(
    sig: np.ndarray,
    order: np.ndarray,
    out: np.ndarray,
    o: np.ndarray,
    c: np.ndarray,
    n: int,
    cost: float,
    t0: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Daily returns (÷ n slots, idle cash earns 0) and the held matrix. Signal/exit read at the close of t act at the open of t+1; a buy costs `cost` (the round trip)."""
    T, S = c.shape
    ret, held_m = np.zeros(T), np.zeros((T, S), bool)
    held, sell, buy = set(), set(), []
    for t in range(max(t0, 1), T):
        r = 0.0
        for s in held:
            x = (o[t, s] if s in sell else c[t, s]) / c[t - 1, s] - 1
            r += x if np.isfinite(x) else 0.0
        held -= sell
        for s in buy:
            x = c[t, s] / o[t, s] - 1
            r += (x if np.isfinite(x) else 0.0) - cost
            held.add(s)
        ret[t] = r / n
        held_m[t, list(held)] = True
        sell = {s for s in held if out[t, s]}
        cand = np.flatnonzero(sig[t])
        cand = cand[np.argsort(order[t, cand], kind="stable")]
        free = n - (len(held) - len(sell))
        buy = [
            int(s) for s in cand if int(s) not in held and t + 1 < T and np.isfinite(o[t + 1, s])
        ][: max(free, 0)]
    return ret, held_m


_G: dict = {}


def _draw(a: tuple[str, int, int]) -> tuple[float, float, float]:
    """One random-order portfolio: arm 'A' breakout, 'B' no breakout condition; returns (CAGR, Sharpe, maxDD)."""
    arm, n, seed = a
    g = _G
    order = np.random.default_rng(seed).random(g["o"].shape)
    return curve(
        portfolio(g["sig_" + arm], order, g["exit_b"], g["o"], g["c"], n, g["cost"], g["r0"])[0][
            g["r0"] :
        ]
    )


def random_order_test(draws: int) -> None:
    import multiprocessing as mp

    print(
        f"\nRANDOM-ORDER TEST ({draws} draws per cell; random candidate order, same exit/cooldown/cost)"
    )
    ref = {
        n: curve(
            portfolio(
                _G["sig_A"], _G["order_b"], _G["exit_b"], _G["o"], _G["c"], n, _G["cost"], _G["r0"]
            )[0][_G["r0"] :]
        )
        for n in (10, 20)
    }
    mref = {
        n: curve(
            portfolio(
                _G["sig_A"], _G["order_m"], _G["exit_b"], _G["o"], _G["c"], n, _G["cost"], _G["r0"]
            )[0][_G["r0"] :]
        )
        for n in (10, 20)
    }
    with mp.get_context("fork").Pool(3) as pool:
        for n in (10, 20):
            res = {
                arm: np.array(pool.map(_draw, [(arm, n, k) for k in range(draws)]))
                for arm in ("A", "B")
            }
            pa, pb = res["A"], res["B"]
            p = lambda x, q: float(np.percentile(x, q))  # noqa: E731
            for nm, r in (("A breakout, random order", pa), ("B any stock, random order", pb)):
                print(
                    f"  N={n:2d} {nm:26s} CAGR p5/med/p95 {100 * p(r[:, 0], 5):+5.1f}/{100 * p(r[:, 0], 50):+5.1f}/{100 * p(r[:, 0], 95):+5.1f}%  Sharpe p5/med/p95 {p(r[:, 1], 5):.2f}/{p(r[:, 1], 50):.2f}/{p(r[:, 1], 95):.2f}  maxDD med {100 * p(r[:, 2], 50):.1f}%"
                )
            print(
                f"       reference: frozen order (126d return) CAGR {100 * ref[n][0]:+.1f}% Sharpe {ref[n][1]:.2f} | momentum-ordered breakout CAGR {100 * mref[n][0]:+.1f}% Sharpe {mref[n][1]:.2f}"
            )
            gain = p(pa[:, 1], 50) - p(pb[:, 1], 50)
            adds = gain >= 0.10 and p(pa[:, 1], 10) > p(pb[:, 1], 50)
            order_matters = ref[n][1] > p(pa[:, 1], 95)
            print(
                f"       breakout condition: median Sharpe gain {gain:+.2f} -> {'ADDS VALUE' if adds else 'adds no clear value'}; ordering: frozen Sharpe {'ABOVE' if order_matters else 'inside'} the random band"
            )


def ordered_cells() -> None:
    g = _G
    print(
        "\nORDERED CELLS (breakout A vs any stock B, same order, same exit/cooldown/cost; paired daily difference A - B)"
    )
    for oname, order in (("12-1 momentum", g["order_m"]), ("126d return", g["order_b"])):
        for n in (10, 20):
            ra, rb = (
                portfolio(g[k], order, g["exit_b"], g["o"], g["c"], n, g["cost"], g["r0"])[0][
                    g["r0"] :
                ]
                for k in ("sig_A", "sig_B")
            )
            (ca, sa, da), (cb, sb, db_) = curve(ra), curve(rb)
            diff, t_, _, _ = span(ra - rb, [])
            print(
                f"  order {oname:14s} N={n:2d}  breakout CAGR {100 * ca:+5.1f}% Sharpe {sa:.2f} maxDD {100 * da:.1f}% | any-stock CAGR {100 * cb:+5.1f}% Sharpe {sb:.2f} maxDD {100 * db_:.1f}% | A-B {100 * diff:+5.1f}%/yr (t {t_:+.1f}) -> {'ADDS VALUE' if diff > 0 and t_ >= 2 else 'adds no clear value'}"
            )


def curve(r: np.ndarray) -> tuple[float, float, float]:
    eq = np.cumprod(1 + r)
    yrs = len(r) / 252
    return (
        float(eq[-1] ** (1 / yrs) - 1),
        float(r.mean() / r.std(ddof=1) * np.sqrt(252)) if r.std() > 0 else 0.0,
        float((eq / np.maximum.accumulate(eq) - 1).min()),
    )


def span(y: np.ndarray, xs: list[np.ndarray]) -> tuple[float, float, float, float]:
    """Regress y on xs: annualised alpha, its NW t, the first beta, R^2."""
    X = np.column_stack([np.ones(len(y))] + xs)
    b, se = ols_nw(y, X, 20)
    res = y - X @ b
    return (
        float(b[0] * 252),
        float(b[0] / se[0]),
        float(b[1]) if len(b) > 1 else 0.0,
        float(1 - res.var() / y.var()),
    )


def signals(C, H, L, V, bad: np.ndarray):  # type: ignore[no-untyped-def]
    """All inputs causal. Returns eligible, B, mrank, mom, below-100dma, breakout-exit, cooldown, rs126."""
    liq = ((C * V).rolling(20, min_periods=15).mean() / 1e7).to_numpy() >= 5.0
    ready = (C.notna().cumsum() >= 252).to_numpy()
    elig = liq & ready & ~bad & np.isfinite(C.to_numpy())
    pc = C.shift(1)
    B = (C > pc.rolling(20).max()).to_numpy(bool, na_value=False)
    mom = mom12_1(C)
    mrank = pd.DataFrame(np.where(elig, mom, np.nan)).rank(axis=1, pct=True).to_numpy()
    tr = np.maximum(H - L, np.maximum((H - pc).abs(), (L - pc).abs()))
    atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    ema50 = C.ewm(span=50, adjust=False).mean()
    exit_b = (((C < ema50).rolling(3).sum() == 3) | (C <= H.rolling(22).max() - 4 * atr)).to_numpy(
        bool, na_value=False
    )
    cool = pd.DataFrame(exit_b).rolling(20, min_periods=1).max().to_numpy(bool)
    below = (C < C.rolling(100).mean()).to_numpy(bool, na_value=True)
    rs126 = C.pct_change(126).where(elig).to_numpy(float)
    return elig, B, mrank, mom, below, exit_b, cool, rs126


def selftest() -> None:
    rng = np.random.default_rng(11)
    T, S = 420, 40
    C = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, (T, S)), axis=0)))
    H, L, V = C * 1.01, C * 0.99, pd.DataFrame(np.full((T, S), 1e9))
    bad = np.zeros((T, S), bool)
    full = signals(C, H, L, V, bad)
    for t in (
        300,
        380,
        419,
    ):  # no look-ahead: a truncated panel gives the same signals on its last row
        cut = signals(*(x.iloc[: t + 1] for x in (C, H, L, V)), bad[: t + 1])
        for a, b in zip(full, cut, strict=True):
            assert np.allclose(a[t], b[t], equal_nan=True)
    X = np.column_stack([np.ones(2000), rng.normal(size=2000)])  # OLS-NW recovers a known model
    y = 0.5 + 2.0 * X[:, 1] + rng.normal(size=2000)
    b, se = ols_nw(y, X, 5)
    assert abs(b[1] - 2.0) < 0.15 and se[1] > 0
    # independence logic: pay driven by momentum ONLY, breakout merely correlates with it -> B alone positive, B joint ~ 0, RETAINED small; momentum keeps its pay
    D, K = 600, 200
    mr = np.array([rng.permutation(K) / (K - 1) for _ in range(D)])
    Bf = (rng.random((D, K)) < 0.05 + 0.4 * mr).astype(
        float
    )  # breakouts cluster among high-momentum names
    fwd = 0.02 * mr + rng.normal(0, 0.05, (D, K))
    el = np.ones((D, K), bool)
    ((ba, _),) = fm(fwd, el, [Bf], 0, 5)
    ((bj, _), (mj, mjt)) = fm(fwd, el, [Bf, mr], 0, 5)
    assert ba > 0.002 and abs(bj) < 0.003 and mj > 0.015 and mjt > 5, (ba, bj, mj)
    assert abs(bj / ba) < 0.4
    fwd2 = (
        0.02 * mr + 0.01 * Bf + rng.normal(0, 0.05, (D, K))
    )  # both carry their own pay -> breakout survives
    ((b2a, _),) = fm(fwd2, el, [Bf], 0, 5)
    ((b2j, _), _) = fm(fwd2, el, [Bf, mr], 0, 5)
    assert b2j > 0.007 and b2j / b2a > 0.5
    f = np.full((T, 5), 100.0)  # engine: flat prices, zero cost -> nothing moves
    r, _ = portfolio(
        np.ones((T, 5), bool), np.zeros((T, 5)), np.zeros((T, 5), bool), f, f, 5, 0.0, 0
    )
    assert np.allclose(r, 0)
    print(
        "selftest ok: signals causal, OLS-NW recovers truth, independence logic separates 'same info' from 'own pay', flat-world equity unchanged"
    )


def main(db: str, random_draws: int = 0, ordered: bool = False) -> None:
    import psycopg
    import study_common as sc
    from study_common import BARS, Costs

    from algo.research import next_session_features as ns

    end = LOCK["holdout_start"]
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
            f" FROM {BARS} WHERE source='kite' AND ts >= '2018-06-01' AND (ts AT TIME ZONE 'Asia/Kolkata')::date < %s ORDER BY instrument_id, ts, dataset_version DESC",
            (end,),
        ).fetchall()
        acts = conn.execute(
            "SELECT instrument_id, ex_date, kind, amount::float8 FROM corporate_action WHERE ex_date >= '2018-01-01' AND ex_date < %s",
            (end,),
        ).fetchall()
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    d["d"] = pd.to_datetime(d["d"])
    O, H, L, C, V = (d.pivot(index="d", columns="iid", values=k).sort_index() for k in "ohlcv")
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    assert idx[-1] < np.datetime64(end), "holdout must not be read"
    T = len(C)
    _, bad = ns.corporate_action_masks(C.index.values, cols, acts)
    elig, B, mrank, mom, below, exit_b, cool, rs126 = signals(C, H, L, V, bad)
    o, c = O.to_numpy(float), C.to_numpy(float)
    r0 = int(np.searchsorted(idx, np.datetime64(FIRST)))
    cost = sc.flat_cost()
    print(
        f"panel {T} sessions x {len(cols)} stocks, dev data to {idx[-1]}, signals from {idx[r0]}; {sc.describe(costs)}; flat cost per round trip {100 * cost:.2f}%"
    )

    # ---------------- LAYER 1
    e = elig.copy()
    e[:r0] = False
    top = (mrank >= 0.8) & e
    pB, pBt = B[e].mean(), B[top].mean()
    phi = np.corrcoef(B[e].astype(float), top[e].astype(float))[0, 1]
    print(
        f"\nLAYER 1a OVERLAP (eligible stock-days {int(e.sum()):,}): P(breakout) {100 * pB:.1f}%, P(breakout | momentum top 20%) {100 * pBt:.1f}%, lift {pBt / pB:.2f}x, phi {phi:+.3f}"
    )
    print(
        "\nLAYER 1b/1c: forward EXCESS return (open t+1 -> open t+1+h, minus same-day liquid mean); coefficients in % per day-regression"
    )
    verdict = {}
    for h in HORIZONS:
        fwd = np.full(o.shape, np.nan)
        fwd[: T - 1 - h] = o[1 + h :] / o[1 : T - h] - 1
        fwd[~np.isfinite(fwd)] = np.nan
        dm = np.nanmean(np.where(e, fwd, np.nan), axis=1)
        cells = {}
        for nm, m in (
            ("mom top20 + B", top & B),
            ("mom top20, no B", top & ~B),
            ("rest + B", e & ~top & B),
            ("rest, no B", e & ~top & ~B),
        ):
            mm = m & np.isfinite(fwd)
            tt, jj = np.nonzero(mm)
            cells[nm] = (len(tt), float(np.mean(fwd[tt, jj] - dm[tt])) if len(tt) else float("nan"))
        print(
            f"  h={h:2d} 2x2 (n, mean excess %): "
            + " | ".join(f"{k}: {v[0]:,} {100 * v[1]:+.2f}" for k, v in cells.items())
        )
        ((ba, bat),) = fm(fwd, e, [B.astype(float)], r0, h)
        ((ma, mat),) = fm(fwd, e, [mrank], r0, h)
        ((bj, bjt), (mj, mjt)) = fm(fwd, e, [B.astype(float), mrank], r0, h)
        print(
            f"        B alone {100 * ba:+.3f}% (t {bat:+.1f}) -> joint {100 * bj:+.3f}% (t {bjt:+.1f}), RETAINED {bj / ba:5.2f} | momentum rank alone {100 * ma:+.3f}% (t {mat:+.1f}) -> joint {100 * mj:+.3f}% (t {mjt:+.1f}), RETAINED {mj / ma:5.2f}"
        )
        verdict[h] = (bj / ba, bjt)

    # ---------------- LAYER 2
    prev = np.vstack([np.full((1, c.shape[1]), np.nan), c[:-1]])
    basket = np.nan_to_num(np.nanmean(np.where(e, c / prev - 1, np.nan), axis=1))
    sig_b = elig & B & ~cool
    sig_m = np.zeros_like(elig)
    me = np.nonzero(
        pd.DatetimeIndex(idx).to_period("M")[1:] != pd.DatetimeIndex(idx).to_period("M")[:-1]
    )[0]
    sig_m[me] = (elig & ~below & np.isfinite(mom))[me]
    order_b, order_m = -np.nan_to_num(rs126, nan=-1e9), -np.nan_to_num(mom, nan=-1e9)
    if random_draws or ordered:
        _G.update(
            sig_A=sig_b,
            sig_B=elig & ~cool,
            order_b=order_b,
            order_m=order_m,
            exit_b=exit_b,
            o=o,
            c=c,
            cost=cost,
            r0=r0,
        )
        return ordered_cells() if ordered else random_order_test(random_draws)
    runs = {}
    for nb, nm in ((N_BO, N_MOM), (10, 10), (20, 20)):
        runs[("B", nb)] = portfolio(sig_b, order_b, exit_b, o, c, nb, cost, r0)
        runs[("M", nm)] = portfolio(sig_m, order_m, below, o, c, nm, cost, r0)
    print(f"\nLAYER 2 PORTFOLIOS (flat start {idx[r0]}; costs in; idle cash 0)")
    for (k, n), (r, hm) in runs.items():
        cg, sh, dd = curve(r[r0:])
        print(
            f"  {'breakout' if k == 'B' else 'momentum':9s} N={n:2d}  CAGR {100 * cg:+6.1f}%  Sharpe {sh:4.2f}  maxDD {100 * dd:6.1f}%  mean exposure {100 * hm[r0:].sum(1).mean() / n:4.0f}%"
        )
    cg, sh, dd = curve(basket[r0:])
    print(
        f"  basket (equal-weight liquid, daily-rebalanced: flatters)  CAGR {100 * cg:+6.1f}%  Sharpe {sh:4.2f}  maxDD {100 * dd:6.1f}%"
    )
    frozen = None
    for pair in ((("B", N_BO), ("M", N_MOM)), (("B", 10), ("M", 10)), (("B", 20), ("M", 20))):
        (rb, hb), (rm, hm) = runs[pair[0]], runs[pair[1]]
        yb, ym, bk = rb[r0:], rm[r0:], basket[r0:]
        jac = float(
            np.mean(
                [
                    (hb[t] & hm[t]).sum() / max((hb[t] | hm[t]).sum(), 1)
                    for t in range(r0, T)
                    if (hb[t] | hm[t]).any()
                ]
            )
        )
        ab, atb, bb, r2b = span(yb, [ym, bk])
        am, atm, bm, r2m = span(ym, [yb, bk])
        exc = np.corrcoef(yb - bk, ym - bk)[0, 1]
        print(
            f"\n  PAIR breakout N={pair[0][1]} vs momentum N={pair[1][1]}: daily corr {np.corrcoef(yb, ym)[0, 1]:+.2f}, corr of returns in excess of the basket {exc:+.2f}, mean holdings Jaccard {jac:.2f}"
        )
        print(
            f"    spanning: breakout ~ momentum + basket: alpha {100 * ab:+.1f}%/yr (t {atb:+.1f}), beta_mom {bb:+.2f}, R2 {r2b:.2f} | momentum ~ breakout + basket: alpha {100 * am:+.1f}%/yr (t {atm:+.1f}), beta_bo {bm:+.2f}, R2 {r2m:.2f}"
        )
        cb, cm, cx = curve(yb), curve(ym), curve(0.5 * yb + 0.5 * ym)
        print(
            f"    50/50 mix: CAGR {100 * cx[0]:+.1f}% Sharpe {cx[1]:.2f} maxDD {100 * cx[2]:.1f}%  (breakout alone {100 * cb[0]:+.1f}% / {cb[1]:.2f} / {100 * cb[2]:.1f}%; momentum alone {100 * cm[0]:+.1f}% / {cm[1]:.2f} / {100 * cm[2]:.1f}%)"
        )
        if frozen is None:
            frozen = (atb, exc)
    # ---------------- reads
    ret20, t20 = verdict[20]
    at, exc = frozen  # type: ignore[misc]
    same = (ret20 < 1 / 3 or t20 < 2) and abs(at) < 2
    indep = ret20 >= 2 / 3 and t20 >= 2 and at >= 2 and exc <= 0.5
    print(
        f"\nFROZEN READS (h=20, frozen pair): breakout RETAINED {ret20:.2f} (joint t {t20:+.1f}); spanning alpha t {at:+.1f}; excess-return corr {exc:+.2f}"
    )
    print(
        "  LABEL:",
        "SAME ONE EFFECT" if same else ("INDEPENDENT" if indep else "PARTLY OVERLAPPING"),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--ordered", action="store_true", help="runs only the ordered-cells test")
    ap.add_argument(
        "--random-order",
        type=int,
        default=0,
        help="draws per cell; runs only the random-order test",
    )
    a = ap.parse_args()
    if a.selftest:
        selftest()
    elif not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    else:
        main(a.db, a.random_order, a.ordered)
