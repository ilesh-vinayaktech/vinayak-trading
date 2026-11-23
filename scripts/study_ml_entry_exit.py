# ruff: noqa: E501, E741
"""ML entry model + ML exit model, walk-forward (2026-11-20). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.

Owner question: one model just for entry and one just for exit - do they beat the rule baseline (12-1 momentum entry, 100-day-average exit)?
DEV DATA ONLY (bars before 2025-01-01, asserted). Engine, universe, costs, next-open fills, 20 slots, idle cash earns 0: as study_entry_exit_matrix.py. Every hold ends after at most 120 sessions (all exits, rule baseline included).
Features (price/volume only, causal, each turned into its cross-sectional percentile among the liquid stocks of that day): ret 5/20/60/120d, 12-1 momentum, vol 20/60d, distance from the 50/100/200-day average, distance from the 252-day high/low, RSI14, ATR14/close, volume ratio 20/60, log traded value 20d, 60-day max drawdown.
No calendar or market-level feature (a tree would memorise the six years).
ENTRY MODEL  LightGBM regressor of the cross-sectional percentile of the next 20 sessions' open-to-open return (open t+1 -> open t+21). Rows: every 5th session, liquid stocks. At each month-end the 40 best predicted among stocks above their 100-day average are candidates (like E1 MOM, only the score differs).
EXIT MODEL   LightGBM classifier on holding-day rows of the rule baseline's candidates (each month-end top-40 by 12-1 momentum, every day of the first 120 sessions after entry): label = the stock UNDERPERFORMS the liquid mean over the next 10 sessions (open d+1 -> open d+11).
             Extra state features: sessions held, return since entry, fall from the highest close since entry, the entry-day momentum percentile. Sell at the open after the first day the predicted probability is >= TAU (0.60, fixed now; 0.50 and 0.70 shown as sensitivity: 3 looks).
WALK-FORWARD For each test year 2021..2024 both models are trained on rows whose label window ended BEFORE that year starts (purged), with fixed hyperparameters (200 trees, 15 leaves, lr 0.05, min 200 per leaf, 0.8 row/column sampling, L2 10): nothing is tuned. Portfolios run 2021-01..2024-12 only.
PORTFOLIOS (same window, same engine): A rule baseline (E1 + 100-day exit) | B ML entry + 100-day exit | C E1 + ML exit | D ML entry + ML exit | controls: R random entry + 100-day exit (5 draws), T E1 + a RANDOM exit with the same daily exit rate as C (5 draws), basket.
DIAGNOSTICS  entry: monthly rank IC of the model score vs the next-20-session return percentile, next to 12-1 momentum's IC; exit: AUC by year of the model vs the 'close under the 100-day average' indicator. If a model does not beat its simple rival here, the portfolio results are noise.
Reported with no single PASS/FAIL: study_momentum_deep's curve report (CAGR, Sharpe, maxDD, recovery, years, rolling windows) plus the monthly excess over the basket with a 99.5% interval (10 looks).
usage: study_ml_entry_exit.py [--db URL] | --selftest"""

import argparse
import os
import sys
import warnings
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_baselines import month_end_rows
from study_momentum_deep import curve_report, mom12_1
from study_trend_cross_deep import CAPITAL, END, simulate

TEST_FROM, TRAIN_FROM, YEARS = "2021-01-01", "2019-06-03", (2021, 2022, 2023, 2024)
N_SLOTS, K, CAP, H_ENTRY, H_EXIT, STEP, TAU = 20, 40, 120, 20, 10, 5, 0.60
LGB = {
    "n_estimators": 200,
    "num_leaves": 15,
    "learning_rate": 0.05,
    "min_child_samples": 200,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "reg_lambda": 10.0,
    "random_state": 7,
    "n_jobs": 3,
    "verbose": -1,
}


def fwd_return(o: np.ndarray, h: int) -> np.ndarray:
    """R[t, j] = open[t+1+h] / open[t+1] - 1 (NaN where either open is missing or the window runs past the data): known only at t+1+h."""
    T = o.shape[0]
    r = np.full(o.shape, np.nan)
    r[: T - 1 - h] = o[1 + h :] / o[1 : T - h] - 1
    return r


def trained_before(t: np.ndarray, h: int, first_test_row: int) -> np.ndarray:
    """Rows usable for training a model that will be used from first_test_row on: the label window (t+1 .. t+1+h) must be over before that row."""
    return t + 1 + h < first_test_row


def holding_rows(eo: np.ndarray, T: int, cap: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    """For each candidate (entry open row eo): the holding days d = eo .. eo+cap-1 as a (n, cap) matrix and a validity mask (the 10-session label window must fit in the data)."""
    d = eo[:, None] + np.arange(cap)[None, :]
    return d, d + 1 + h < T


def first_hit(p: np.ndarray, valid: np.ndarray, tau: float) -> np.ndarray:
    """Per candidate the index k of the first valid holding day with p >= tau (cap if none)."""
    hit = valid & (p >= tau)
    return np.where(hit.any(1), hit.argmax(1), p.shape[1])


def monthly_pick(
    score: np.ndarray, ok: np.ndarray, rebal: np.ndarray, k: int
) -> tuple[np.ndarray, np.ndarray]:
    ts, js = [], []
    for t in rebal:
        cand = np.nonzero(ok[t] & np.isfinite(score[t]))[0]
        pick = cand[np.argsort(-score[t, cand], kind="stable")[:k]]
        ts += [int(t)] * len(pick)
        js += [int(j) for j in pick]
    return np.array(ts, dtype=int), np.array(js, dtype=int)


def selftest() -> None:
    o = np.tile(np.arange(1.0, 13.0)[:, None], (1, 2))  # open = 1..12
    r = fwd_return(o, 3)
    assert (
        abs(r[0, 0] - (5 / 2 - 1)) < 1e-12
        and abs(r[1, 0] - (6 / 3 - 1)) < 1e-12
        and np.isnan(r[8, 0])
    ), "open[t+1+h]/open[t+1]-1"
    t = np.array([0, 5, 10, 20])
    assert list(trained_before(t, 10, 17)) == [True, True, False, False]
    d, valid = holding_rows(np.array([3, 85]), 100, 5, 10)
    assert (
        list(d[0]) == [3, 4, 5, 6, 7]
        and valid[0].all()
        and list(valid[1]) == [True, True, True, True, False]
    )  # d=89: 89+11 = 100 >= T
    p = np.array([[0.1, 0.7, 0.9], [0.1, 0.2, 0.3], [0.8, 0.1, 0.1]])
    assert list(first_hit(p, np.ones_like(p, bool), 0.6)) == [1, 3, 0]
    assert list(first_hit(p, np.array([[1, 0, 1], [1, 1, 1], [0, 1, 1]], bool), 0.6)) == [
        2,
        3,
        3,
    ], "an invalid day never triggers"
    t_, j_ = monthly_pick(
        np.array([[1.0, 3.0, 2.0]] * 4), np.ones((4, 3), bool), np.array([1, 3]), 2
    )
    assert list(j_) == [1, 2, 1, 2] and list(t_) == [1, 1, 3, 3]
    print(
        "selftest ok: forward label alignment, purge rule, holding rows, first hit with validity, month-end picks"
    )


def main(db: str) -> None:
    import lightgbm as lgb
    import psycopg
    import study_common as sc
    from sklearn.metrics import roc_auc_score
    from study_common import BARS, Costs

    from algo.research import next_session_features as ns

    warnings.filterwarnings("ignore")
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
        costs = Costs(conn)
    d = pd.DataFrame(rows, columns=["iid", "d", "o", "h", "l", "c", "v"])
    d["d"] = pd.to_datetime(d["d"])
    O, H, L, C, V = (
        d.pivot(index="d", columns="iid", values=k).sort_index() for k in ("o", "h", "l", "c", "v")
    )
    idx, cols = C.index.values.astype("datetime64[D]"), list(C.columns)
    T = len(C)
    o, c, v = (x.to_numpy(float) for x in (O, C, V))
    cff = C.ffill().to_numpy(float)
    _, bad = ns.corporate_action_masks(C.index.values, cols, acts)
    turn20 = (C * V).rolling(20, min_periods=15).mean()
    liquid = (turn20 / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    assert idx[-1] < np.datetime64(END), "holdout must not be read"
    r_train0 = int(np.searchsorted(idx, np.datetime64(TRAIN_FROM)))
    r0 = int(np.searchsorted(idx, np.datetime64(TEST_FROM)))
    dates = idx[r0:]
    ystart = {y: int(np.searchsorted(idx, np.datetime64(f"{y}-01-01"))) for y in YEARS}
    year_of = idx.astype("datetime64[Y]").astype(int) + 1970
    print(
        f"panel {T} sessions x {len(cols)} stocks, dev data to {idx[-1]}; training rows from {idx[r_train0]}, test window {idx[r0]}..{idx[-1]}; {sc.describe(costs)}"
    )

    # ---- features: cross-sectional percentile among the liquid stocks of the day
    sma = {n: C.rolling(n, min_periods=int(n * 0.8)).mean() for n in (50, 100, 200)}
    d1 = C.diff()
    rsi = 100 - 100 / (
        1
        + d1.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        / (-d1.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    )
    trng = np.maximum(
        np.maximum((H - L).to_numpy(), (H - C.shift()).abs().to_numpy()),
        (L - C.shift()).abs().to_numpy(),
    )
    atrpct = (
        pd.DataFrame(trng, index=C.index, columns=C.columns).ewm(alpha=1 / 14, adjust=False).mean()
        / C
    )
    raw = {
        "ret5": C / C.shift(5) - 1, "ret20": C / C.shift(20) - 1, "ret60": C / C.shift(60) - 1, "ret120": C / C.shift(120) - 1,
        "mom12_1": pd.DataFrame(mom12_1(C), index=C.index, columns=C.columns),
        "vol20": C.pct_change().rolling(20, min_periods=15).std(), "vol60": C.pct_change().rolling(60, min_periods=50).std(),
        "d_sma50": C / sma[50] - 1, "d_sma100": C / sma[100] - 1, "d_sma200": C / sma[200] - 1,
        "d_hi252": C / C.rolling(252, min_periods=200).max() - 1, "d_lo252": C / C.rolling(252, min_periods=200).min() - 1,
        "rsi14": rsi, "atrpct": atrpct, "volratio": V.rolling(20, min_periods=15).mean() / V.rolling(60, min_periods=50).mean(),
        "logturn": np.log(turn20.where(turn20 > 0)), "maxdd60": C / C.rolling(60, min_periods=50).max() - 1,
    }  # fmt: skip
    liq_df = pd.DataFrame(liquid, index=C.index, columns=C.columns)
    names = list(raw)
    F = np.stack(
        [raw[n].where(liq_df).rank(axis=1, pct=True).to_numpy(np.float32) for n in names]
    )  # (nf, T, S)
    mom = mom12_1(C)
    pct_mom = (
        pd.DataFrame(mom, index=C.index, columns=C.columns)
        .where(liq_df)
        .rank(axis=1, ascending=False, pct=True)
        .to_numpy()
    )  # 0 = strongest
    below = (C < sma[100]).to_numpy()
    U = liquid & ~below & np.isfinite(C.to_numpy())
    mrows_all = month_end_rows(idx, r_train0)
    mrows = month_end_rows(idx, r0)

    # ---- labels (each is known only after its window; the purge rule keeps them out of earlier models)
    R20, R10 = fwd_return(o, H_ENTRY), fwd_return(o, H_EXIT)
    y_entry = (
        pd.DataFrame(R20, index=C.index, columns=C.columns)
        .where(liq_df)
        .rank(axis=1, pct=True)
        .to_numpy()
    )
    basket10 = np.nanmean(np.where(liquid, R10, np.nan), axis=1)
    under = (R10 < basket10[:, None]).astype(float)
    under[~np.isfinite(R10)] = np.nan

    # ---- entry model walk-forward: SCORE at the month-ends of each test year
    SCORE = np.full((T, len(cols)), np.nan)
    ic_rows = []
    for Y in YEARS:
        rows_t = np.arange(r_train0, ystart[Y], STEP)
        rows_t = rows_t[trained_before(rows_t, H_ENTRY, ystart[Y])]
        ti, jj = np.nonzero(liquid[rows_t] & np.isfinite(y_entry[rows_t]))
        tt = rows_t[ti]
        m = lgb.LGBMRegressor(**LGB).fit(F[:, tt, jj].T, y_entry[tt, jj])
        for t in mrows[year_of[mrows] == Y]:
            js = np.nonzero(liquid[t])[0]
            SCORE[t, js] = m.predict(F[:, t, js].T)
            ok = np.isfinite(y_entry[t, js])
            if ok.sum() > 50:
                ic_rows.append(
                    (
                        Y,
                        pd.Series(SCORE[t, js][ok]).corr(
                            pd.Series(y_entry[t, js][ok]), method="spearman"
                        ),
                        pd.Series(mom[t, js][ok]).corr(
                            pd.Series(y_entry[t, js][ok]), method="spearman"
                        ),
                    )
                )
    ic = pd.DataFrame(ic_rows, columns=["year", "model", "mom12_1"])
    print(
        "\nENTRY MODEL DIAGNOSTIC: mean monthly rank IC with the next-20-session return percentile (liquid stocks)"
    )
    g = ic.groupby("year").mean()
    g.loc["all"] = ic[["model", "mom12_1"]].mean()
    print(g.round(3).to_string())

    # ---- exit model: trained on the rule baseline's holdings
    hold_t, hold_j = monthly_pick(mom, U, mrows_all, K)
    eo1 = hold_t + 1
    ok_e = eo1 < T

    def state_features(
        t_: np.ndarray, j_: np.ndarray, eo: np.ndarray, dd: np.ndarray
    ) -> np.ndarray:
        """(n, cap, nf+4): the day's cross-sectional features + sessions held, return since entry, fall from the highest close since entry, the entry-day momentum percentile."""
        dc = np.minimum(dd, T - 1)
        base = np.stack([F[f][dc, j_[:, None]] for f in range(len(names))], axis=-1)
        cl = cff[dc, j_[:, None]]
        high = np.maximum.accumulate(np.where(np.isfinite(cl), cl, -np.inf), axis=1)
        held = (dd - eo[:, None]).astype(np.float32)
        ent = o[np.minimum(eo, T - 1), j_][:, None]
        return np.concatenate(
            [
                base,
                held[..., None],
                (cl / ent - 1)[..., None],
                (cl / high - 1)[..., None],
                np.repeat(pct_mom[t_, j_][:, None, None], dd.shape[1], 1),
            ],
            axis=-1,
        ).astype(np.float32)

    hold_t, hold_j, eo1 = hold_t[ok_e], hold_j[ok_e], eo1[ok_e]
    D1, V1 = holding_rows(eo1, T, CAP, H_EXIT)
    D1c = np.minimum(D1, T - 1)
    X1 = state_features(hold_t, hold_j, eo1, D1)
    Y1 = under[D1c, hold_j[:, None]]
    ok1 = V1 & np.isfinite(Y1) & np.isfinite(o[eo1, hold_j])[:, None]
    exit_models = {
        Y: lgb.LGBMClassifier(**LGB).fit(
            X1[ok1 & trained_before(D1, H_EXIT, ystart[Y])],
            Y1[ok1 & trained_before(D1, H_EXIT, ystart[Y])],
        )
        for Y in YEARS
    }
    print(
        "\nEXIT MODEL DIAGNOSTIC: AUC for 'underperforms the liquid mean over the next 10 sessions' on the baseline's holding days of each test year"
    )
    auc_rows = []
    for Y in YEARS:
        sel = ok1 & (year_of[D1c] == Y)
        pr = exit_models[Y].predict_proba(X1[sel])[:, 1]
        dist = -F[names.index("d_sma100")][D1c, hold_j[:, None]][sel]
        fin = np.isfinite(
            dist
        )  # the percentile is undefined on days the stock was not liquid: compare all three on the same defined rows
        auc_rows.append(
            (
                Y,
                roc_auc_score(Y1[sel][fin], pr[fin]),
                roc_auc_score(Y1[sel][fin], below[D1c, hold_j[:, None]][sel][fin]),
                roc_auc_score(Y1[sel][fin], dist[fin]),
            )
        )
    print(
        pd.DataFrame(auc_rows, columns=["year", "model", "under 100d avg", "-dist_sma100 pct"])
        .round(3)
        .to_string(index=False)
    )

    def p_matrix(t_: np.ndarray, j_: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        eo = t_ + 1
        dd, vv = holding_rows(eo, T, CAP, H_EXIT)
        dc = np.minimum(dd, T - 1)
        Xs = state_features(t_, j_, eo, dd)
        p = np.full(dd.shape, np.nan)
        for Y in YEARS:
            sel = vv & (year_of[dc] == Y) & np.isfinite(o[np.minimum(eo, T - 1), j_])[:, None]
            if sel.any():
                p[sel] = exit_models[Y].predict_proba(Xs[sel])[:, 1]
        return p, vv, eo

    # ---- costs and runner
    sc.ORDER_VALUE = sc.Decimal(CAPITAL / N_SLOTS)
    ov = float(sc.ORDER_VALUE)
    chg_b = np.array([costs.charges(pd.Timestamp(idx[r]).date(), "BUY") for r in range(T)])
    chg_s = np.array([costs.charges(pd.Timestamp(idx[r]).date(), "SELL") for r in range(T)])
    fl = lambda a: np.where(np.isfinite(a) & (a > 0), a, 1.0)  # noqa: E731
    slip = lambda t: np.minimum(5 + 500 * ov / np.maximum(t, 1.0), 1000) / 1e4  # noqa: E731

    def make(
        t_: np.ndarray, j_: np.ndarray, x_row: np.ndarray, rank: np.ndarray
    ) -> dict[str, np.ndarray]:
        """x_row = the row of the triggering close (the 120-session cap applies); sold at the next open."""
        keep = (t_ + 1 < T) & np.isfinite(o[np.minimum(t_ + 1, T - 1), j_])
        t_, j_, x_row, rank = t_[keep], j_[keep], x_row[keep], rank[keep]
        eo = t_ + 1
        xo = np.minimum(np.minimum(x_row, eo + CAP - 1) + 1, T)
        for _ in range(5):
            gap = (xo < T) & ~np.isfinite(o[np.minimum(xo, T - 1), j_])
            xo = np.where(gap, xo + 1, xo)
        k = (xo >= T) | np.isfinite(o[np.minimum(xo, T - 1), j_])
        t_, j_, eo, xo, rank = t_[k], j_[k], eo[k], np.minimum(xo[k], T), rank[k]
        xo_ = np.minimum(xo, T - 1)
        return {
            "t": t_,
            "j": j_,
            "eo": eo,
            "xo": xo,
            "rank": rank,
            "ec": chg_b[eo] + slip(fl(o[eo, j_] * v[eo, j_])),
            "xc": chg_s[xo_] + slip(fl(o[xo_, j_] * v[xo_, j_])),
        }

    nb = np.minimum.accumulate(np.where(below, np.arange(T)[:, None], T + 10_000)[::-1], axis=0)[
        ::-1
    ]
    rule_exit = lambda t_, j_: nb[np.minimum(t_ + 1, T - 1), j_]  # noqa: E731
    ml_exit = lambda t_, j_, tau: (t_ + 1) + first_hit(*p_matrix(t_, j_)[:2], tau)  # noqa: E731

    def run(tr: dict[str, np.ndarray]) -> dict:
        res = simulate(o, cff, tr, N_SLOTS, r0, CAPITAL)
        eq = res["eq"][r0:] / CAPITAL
        assert np.isfinite(eq).all(), "NaN equity"
        return {
            "eq": eq,
            "expo": float(np.nanmean(res["exposure"][r0:])),
            "trades": len(res["done"]),
            "hold": float(np.mean([h for _, h in res["done"]])) if res["done"] else float("nan"),
        }

    bm = np.full(T, np.nan)
    pm, last_m, lvl = pd.DatetimeIndex(idx).to_period("M"), None, 1.0
    for r in range(r0, T):
        if pm[r] != last_m:
            mem, base, last_m, lvl0 = (
                liquid[r - 1] & np.isfinite(cff[r - 1]),
                cff[r - 1],
                pm[r],
                lvl,
            )
        bm[r] = lvl = lvl0 * np.nanmean(cff[r, mem] / base[mem])
    bm = bm[r0:] / bm[r0]
    z = NormalDist().inv_cdf(1 - 0.05 / 10 / 2)

    def show(name: str, r_: dict) -> None:
        l1, l2 = curve_report(r_["eq"], bm, dates, z)
        print(
            f"  {name:22s} {l1}\n{l2}\n{'':24s}exposure {100 * r_['expo']:.0f}%  trades {r_['trades']}  mean hold {r_['hold']:.0f} sessions"
        )

    e1t, e1j = monthly_pick(
        mom, U, mrows, K
    )  # the rule baseline's candidates inside the test window
    mlt, mlj = monthly_pick(SCORE, U, mrows, K)
    print(
        f"\nPORTFOLIOS 2021-2024 (20 slots, Rs 10,00,000, walk-forward models); candidates: E1 {len(e1t)}, ML {len(mlt)}"
    )
    show("basket", {"eq": bm, "expo": 1.0, "trades": 0, "hold": float("nan")})
    show("A E1 + 100d exit", run(make(e1t, e1j, rule_exit(e1t, e1j), mom[e1t, e1j])))
    show("B ML entry + 100d exit", run(make(mlt, mlj, rule_exit(mlt, mlj), SCORE[mlt, mlj])))
    rates = {}
    for tau in (TAU, 0.50, 0.70):
        p, vv, _ = p_matrix(e1t, e1j)
        rates[tau] = float(np.mean((p >= tau)[vv]))
        show(
            f"C E1 + ML exit t={tau:.2f}",
            run(make(e1t, e1j, ml_exit(e1t, e1j, tau), mom[e1t, e1j])),
        )
        print(f"{'':24s}(share of holding days at or above the threshold: {100 * rates[tau]:.1f}%)")
        show(
            f"D ML + ML exit t={tau:.2f}",
            run(make(mlt, mlj, ml_exit(mlt, mlj, tau), SCORE[mlt, mlj])),
        )
    ur = np.nonzero(U[mrows])
    rt, rj = mrows[ur[0]], ur[1]
    rs = [
        run(make(rt, rj, rule_exit(rt, rj), np.random.default_rng(k).random(len(rt))))
        for k in range(5)
    ]
    show("R random entry + 100d", sorted(rs, key=lambda s: s["eq"][-1])[2])
    tw = []
    for k in range(5):
        rg = np.random.default_rng(100 + k)
        hit = rg.random((len(e1t), CAP)) < rates[TAU]
        tw.append(
            run(make(e1t, e1j, e1t + 1 + np.where(hit.any(1), hit.argmax(1), CAP), mom[e1t, e1j]))
        )
    show("T E1 + random exit", sorted(tw, key=lambda s: s["eq"][-1])[2])
    print(
        "\nread: models are trained on earlier years only and fixed; the diagnostics above say whether they beat the simple rival (12-1 momentum's IC, the 100-day-average indicator's AUC). Four test years, one development period, 10 looks: a lead at most."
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
