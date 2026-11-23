# ruff: noqa: E501
"""Linear (ridge) regression for next-move prediction (2026-11-23). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
DEV DATA ONLY: bars before 2025-01-01 are judged; the 2025-26 holdout is NOT read. Same panel, target, folds, rows and metrics as study_lstm_daily.py.
Target: excess return over H sessions (beats the median liquid stock), H = 5 and 21; the regression target is the per-day rank of it.
Models (ridge alpha fixed, nothing tuned on a judged year):
  OWN   one ridge per stock on its OWN history only (returns of the last 10 sessions + 20-session return), fitted on that stock's rows before the fold cutoff (>= 250 rows needed). The idea as asked: "a regression on the given stock's data".
  POOL  one ridge for all stocks on the product's 21 features + mom12_1 + deliv60, each ranked across stocks per day (missing = 0).
  Compared with V0 (the product's gradient boosting) and POOL4 (no-fit rank pool) on the same rows.
Reading (frozen): a model is worth anything only if its mean daily rank IC > 0 in all 3 folds AND the paired monthly-clustered IC difference against POOL4 has t >= 2 in its favour. Anything else is FAIL.
usage: study_ridge.py [--db URL] | --selftest"""

import argparse
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_common as sc
import study_rise_odds_upgrade as ru

from algo.market import rise_odds as ro

ALPHA_OWN, ALPHA_POOL, MAX_ROWS, MIN_OWN = 50.0, 1000.0, 400_000, 250
POOL_FEATS = (*ro.FEATURES, "mom12_1", "deliv60")


def ridge_fit(X: np.ndarray, y: np.ndarray, alpha: float) -> np.ndarray:
    """Weights (last = intercept) of a ridge regression on standardised-by-caller columns."""
    A = np.column_stack([X, np.ones(len(X))]).astype("float64")
    pen = alpha * np.eye(A.shape[1])
    pen[-1, -1] = 0
    return np.linalg.solve(A.T @ A + pen, A.T @ y)


def ridge_predict(w: np.ndarray, X: np.ndarray) -> np.ndarray:
    return np.column_stack([X, np.ones(len(X))]) @ w


def own_lags(p: ro.Panel) -> np.ndarray:
    """(days, stocks, 11): the returns of the last 10 sessions and the 20-session return, known at the day's close."""
    r1 = (p.close / p.close.shift(1) - 1).clip(-0.25, 0.25)
    cols = [r1.shift(k).to_numpy() for k in range(10)] + [
        (p.close / p.close.shift(20) - 1).clip(-1, 1).to_numpy()
    ]
    return np.stack(cols, axis=-1).astype("float32")


def selftest() -> None:
    rng = np.random.default_rng(0)
    X = rng.normal(size=(5000, 3))
    y = 2 * X[:, 0] - X[:, 2] + rng.normal(0, 0.1, 5000)
    w = ridge_fit(X, y, 1.0)
    assert np.allclose(w[:3], [2, 0, -1], atol=0.05), w
    assert np.corrcoef(ridge_predict(w, X), y)[0, 1] > 0.99
    print("selftest ok: ridge recovers a planted linear signal")


def main(db: str) -> None:
    import psycopg

    with psycopg.connect(db) as conn:
        sc.use_kite_panel(ro)
        p = ro.load_panel(conn, ru.FROM, ru.LAST)
    days = np.array(p.close.index, dtype="datetime64[D]")
    feats = ro.features(p) | ru.extra(p)
    ranked = [
        (feats[k].rank(axis=1, pct=True) - 0.5).fillna(0).to_numpy().astype("float32")
        for k in POOL_FEATS
    ]
    lags = own_lags(p)
    print(
        f"panel {p.close.shape}; pooled features {len(POOL_FEATS)}; own lags {lags.shape[-1]}; folds {[f.year for f in ru.FOLDS]}\n"
    )
    results: dict[str, list[dict[str, float]]] = {}
    kept: dict[tuple[str, int], dict[str, np.ndarray]] = {}
    for h in (5, 21):
        ex = ro.excess(p, [], h)
        ex.loc[days < ru.START] = np.nan
        exn = ex.to_numpy()
        yrank = (ex.rank(axis=1, pct=True) - 0.5).to_numpy()
        ro.target = lambda p_, s_, kind, horizon, ex=ex: ex  # type: ignore[assignment]
        ro.KINDS["rel"] = ro.FEATURES
        for fold in ru.FOLDS:
            cutoff = np.datetime64(fold - timedelta(days=2 * h + 10))
            tr = np.isfinite(exn) & (days < cutoff)[:, None]
            inyear = (days >= np.datetime64(fold)) & (
                days < np.datetime64(date(fold.year + 1, 1, 1))
            )
            where = np.isfinite(exn) & inyear[:, None]
            pf = {k: feats[k].to_numpy()[where] for k in ru.POOL}
            di, sj = np.nonzero(where)
            keep = np.all([np.isfinite(pf[k]) for k in ru.POOL], axis=0) & np.isfinite(
                lags[di, sj]
            ).all(axis=1)
            di, sj = di[keep], sj[keep]
            e, dk, mk = exn[where][keep], days[di], pf["mom12_1"][keep]
            # POOL ridge
            ti, tj = np.nonzero(tr & np.isfinite(yrank))
            pick = np.random.default_rng(0).choice(len(ti), min(MAX_ROWS, len(ti)), replace=False)
            ti, tj = ti[pick], tj[pick]
            w = ridge_fit(np.column_stack([r[ti, tj] for r in ranked]), yrank[ti, tj], ALPHA_POOL)
            s_pool = ridge_predict(w, np.column_stack([r[di, sj] for r in ranked]))
            # OWN ridge, one per stock
            s_own = np.zeros(len(di))
            for s in np.unique(sj):
                ti_s = np.nonzero(tr[:, s] & np.isfinite(lags[:, s]).all(axis=1))[0]
                m = sj == s
                if len(ti_s) < MIN_OWN:
                    s_own[m] = np.nan
                    continue
                X = lags[ti_s, s]
                mu, sd = X.mean(0), X.std(0) + 1e-9
                w = ridge_fit((X - mu) / sd, yrank[ti_s, s], ALPHA_OWN)
                s_own[m] = ridge_predict(w, (lags[di[m], s] - mu) / sd)
            # V0 and POOL4
            X0, y0 = ro.training_set(p, feats, [], fold, h, "rel")
            gb = ro.fit(X0, y0)
            Xj, _, _ = ro._stack(
                feats, pd.DataFrame(where, index=ex.index, columns=ex.columns), ro.FEATURES
            )
            kk = keep
            s_gb = gb.predict_proba(Xj)[:, 1][kk]
            pool4 = (
                pd.DataFrame(pf)
                .assign(d=np.nonzero(where)[0])
                .groupby("d")
                .rank(pct=True)[list(ru.POOL)]
                .mean(axis=1)
                .to_numpy()[kk]
            )
            ok = np.isfinite(s_own)  # judge every model on the rows OWN can score
            for name, sc_ in (
                (f"OWN@{h}", s_own),
                (f"POOL@{h}", s_pool),
                (f"V0@{h}", s_gb),
                (f"POOL4@{h}", pool4),
            ):
                r = ru.metrics(sc_[ok], e[ok], di[ok])
                r["net"] = r["top5_edge"] - ru.COST
                results.setdefault(name, []).append(r)
                kept[(name, fold.year)] = {"s": sc_[ok], "e": e[ok], "d": dk[ok], "m": mk[ok]}
                print(
                    f"  H{h} {fold.year} {name:9s} AUC {r['auc']:.4f}  top5 edge {100 * r['top5_edge']:+.2f}%  net {100 * r['net']:+.2f}%  IC {r['ic']:+.4f}  rows {int(ok.sum())}",
                    flush=True,
                )
    print("\nMEAN OVER 3 FOLDS [2022 2023 2024]")
    for k, rs in results.items():
        f = lambda key, rs=rs: float(np.mean([x[key] for x in rs]))  # noqa: E731
        print(
            f"  {k:9s} AUC {f('auc'):.4f}  net/trade {100 * f('net'):+.2f}%  IC {f('ic'):+.4f} [{' '.join(f'{x["ic"]:+.4f}' for x in rs)}]"
        )
    ds = {n: pd.concat([ru.day_stats(kept[(n, f.year)]) for f in ru.FOLDS]) for n in results}
    print("\nPAIRED (mean daily IC difference, t over calendar months)")
    for h in (5, 21):
        for a in (f"OWN@{h}", f"POOL@{h}"):
            for b in (f"POOL4@{h}", f"V0@{h}"):
                m, t, n = ru.paired_t(ds[a]["ic"], ds[b]["ic"])
                print(f"  {a:9s} - {b:9s} {m:+.4f}  t {t:+5.2f}  months {n}")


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
