# ruff: noqa: E501
"""Rise-odds upgrade test (2026-11-22): can the research since 2026-11-18 improve the rise-odds model? RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
DEV DATA ONLY: bars before 2025-01-01 (config/research_holdout.json); the 2025-26 holdout is NOT read. The product, its tables and its model files are not touched.
Model, features, target, split mask and fit() are the PRODUCT's (algo.market.rise_odds): 'rel' = beats the median liquid stock over the next H sessions; gradient boosting, same hyper-parameters, no tuning.
Variants:  V0 product features (21), H=5 | V1 V0 + mom12_1 (close[t-21]/close[t-252]-1) + deliv60 (60-session delivery qty / volume), H=5 | V2 V0, H=21 | V3 V1, H=21 | V0n V0 on the product's own NSE-raw panel + split mask (V0-V3 use Kite adjusted bars).
Benchmark POOL4 (no fitting): mean of the day's percentile ranks of mom12_1, deliv60, -r5, d52h among liquid stocks.
Walk-forward, 3 folds: train rows end >= 2H+10 days before the fold start (the product's rule); judge the calendar year after: 2022 / 2023 / 2024. Rows before 2019-10-15 (no delivery data) are never used; judged rows are those where the POOL4 score exists, for every variant.
Per variant and fold: AUC, top-5% hit rate and mean excess return per trade (net = minus the 0.40% round-trip cost of study_common), bottom-25% lag rate, mean daily rank IC.
Reading (frozen): V1 beats V0 only if AUC is higher by >= 0.003 in >= 2 of 3 folds AND the 3-fold mean top-5% excess is higher. A horizon-21 variant is useful only if its mean net excess per trade is > 0 in >= 2 of 3 folds. The model is worth keeping over POOL4 only if its mean IC and AUC are higher in >= 2 of 3 folds.
ATTRIBUTION (added 2026-11-22 BEFORE its first run, after an owner review): for every variant, daily rank IC, IC of 12-1 momentum alone, PARTIAL IC of the score given momentum, IC of the rank-average of score and momentum, plus paired monthly-clustered tests V1-V0, V3-V2, V0-POOL4@5, V2-POOL4@21, V0-V0n.
Reading (frozen): a score adds information beyond momentum only if its partial IC is > 0.01 AND its rank-average with momentum has a higher IC than momentum alone; a paired difference counts only with |t| >= 2 over the months. No portfolio CAGR / regime split here (a later step if something survives).
usage: study_rise_odds_upgrade.py [--db URL] | --selftest"""

import argparse
import os
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_common as sc

from algo.market import rise_odds as ro

FROM, LAST = date(2018, 6, 1), date(2024, 12, 31)
START = np.datetime64("2019-10-15")
FOLDS = (date(2022, 1, 1), date(2023, 1, 1), date(2024, 1, 1))
COST = 0.0040
POOL = ("mom12_1", "deliv60", "nr5", "d52h")


def extra(p: ro.Panel) -> dict[str, pd.DataFrame]:
    """mom12_1, deliv60 and the reversal score nr5 = -r5, each known at the day's close."""
    c, v, dq = p.close, p.volume, p.delivery
    seen = dq.notna()
    return {
        "mom12_1": c.shift(21) / c.shift(252) - 1,
        "deliv60": dq.rolling(60, min_periods=40).sum()
        / v.where(seen).rolling(60, min_periods=40).sum()
        * 100,
        "nr5": -(c / c.shift(5) - 1),
    }


def metrics(score: np.ndarray, ex: np.ndarray, day: np.ndarray) -> dict[str, float]:
    """AUC, top-5% hit/edge, bottom-25% lag rate and mean daily rank IC of `score` against the excess return `ex` (rows grouped by `day`)."""
    df = pd.DataFrame({"d": day, "s": score, "e": ex})
    pct = df.groupby("d")["s"].rank(pct=True)
    top, bot = pct >= 0.95, pct <= 0.25
    ic = (
        df.assign(rs=pct, re=df.groupby("d")["e"].rank(pct=True))
        .groupby("d")
        .apply(lambda g: g["rs"].corr(g["re"]), include_groups=False)
    )
    return {
        "auc": float(roc_auc_score(ex > 0, score)),
        "top5_hit": float((ex[top] > 0).mean()),
        "top5_edge": float(ex[top].mean()),
        "bot25_lag": float((ex[bot] <= 0).mean()),
        "ic": float(ic.mean()),
    }


def day_stats(k: dict[str, np.ndarray]) -> pd.DataFrame:
    """Per day: rank IC of the score `s` vs excess `e`, of 12-1 momentum `m` vs `e`, the PARTIAL IC of s given m, the IC of the rank-average of s and m, and corr(s, m)."""
    df = pd.DataFrame({"d": k["d"], "s": k["s"], "e": k["e"], "m": k["m"]})
    g = df.groupby("d")
    rk = pd.DataFrame({c: g[c].rank(pct=True) for c in ("s", "e", "m")}).assign(d=df["d"])
    rk["c"] = rk["s"] + rk["m"]

    def f(x: pd.DataFrame) -> pd.Series:
        cse, csm, cme = x["s"].corr(x["e"]), x["s"].corr(x["m"]), x["m"].corr(x["e"])
        return pd.Series(
            {
                "ic": cse,
                "mom": cme,
                "part": (cse - csm * cme) / np.sqrt((1 - csm**2) * (1 - cme**2)),
                "comb": x["c"].corr(x["e"]),
                "corr_sm": csm,
            }
        )

    return rk.groupby("d").apply(f, include_groups=False)


def paired_t(a: pd.Series, b: pd.Series) -> tuple[float, float, int]:
    """Mean and t of the difference of two daily IC series, clustered by calendar month (one number per month: overlapping days are not independent)."""
    d = (a - b).dropna()
    m = d.groupby(pd.DatetimeIndex(d.index).to_period("M")).mean()
    return float(m.mean()), float(m.mean() / (m.std(ddof=1) / np.sqrt(len(m)))), len(m)


def attribution(kept: dict[tuple[str, int], dict[str, np.ndarray]]) -> None:
    names = list(dict.fromkeys(n for n, _ in kept))
    ds = {
        n: pd.concat([day_stats(kept[(n, y)]) for y in sorted(y for m, y in kept if m == n)])
        for n in names
    }
    print(
        "\nATTRIBUTION vs 12-1 momentum (daily rank IC, 3 folds pooled; part = IC of the score after removing what 12-1 momentum explains; comb = rank-average of score and momentum)"
    )
    for n, s in ds.items():
        print(
            f"  {n:8s} IC {s['ic'].mean():+.4f}  momentum alone {s['mom'].mean():+.4f}  partial {s['part'].mean():+.4f}  comb {s['comb'].mean():+.4f}  corr(score, momentum) {s['corr_sm'].mean():+.2f}"
        )
    print("\nPAIRED (mean daily IC difference, t over calendar months)")
    for a, b in (("V1", "V0"), ("V3", "V2"), ("V0", "POOL4@5"), ("V2", "POOL4@21"), ("V0", "V0n")):
        m, t, n = paired_t(ds[a]["ic"], ds[b]["ic"])
        print(f"  {a:8s} - {b:8s} {m:+.4f}  t {t:+5.2f}  months {n}")


def selftest() -> None:
    rng = np.random.default_rng(2)
    T, S = 400, 30
    c = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (T, S)), axis=0)))
    v = pd.DataFrame(rng.uniform(1e5, 2e5, (T, S)))
    dq = v * rng.uniform(0.2, 0.8, (T, S))
    p = ro.Panel(c * 1.01, c * 0.99, c, v, dq)
    full = extra(p)
    for t in (300, 399):  # no look-ahead
        cut = extra(
            ro.Panel(
                p.high.iloc[: t + 1],
                p.low.iloc[: t + 1],
                c.iloc[: t + 1],
                v.iloc[: t + 1],
                dq.iloc[: t + 1],
            )
        )
        for k in full:
            assert np.allclose(cut[k].iloc[t], full[k].iloc[t], equal_nan=True), k
    e = rng.normal(0, 1, 3000)
    d = np.repeat(np.arange(30), 100)
    m = metrics(e, e, d)
    assert (
        m["auc"] == 1.0
        and m["top5_hit"] == 1.0
        and m["bot25_lag"] == 1.0
        and abs(m["ic"] - 1) < 1e-9
    )
    z = metrics(rng.normal(0, 1, 3000), e, d)
    assert abs(z["auc"] - 0.5) < 0.05 and abs(z["ic"]) < 0.1
    m = rng.normal(0, 1, 3000)
    ds = day_stats(
        {
            "d": np.repeat(np.datetime64("2022-01-03") + np.arange(30), 100),
            "s": m + rng.normal(0, 2, 3000),
            "e": m + rng.normal(0, 0.5, 3000),
            "m": m,
        }
    )
    assert ds["part"].mean() < 0.5 * ds["ic"].mean(), (
        "a score that is momentum plus noise has little partial IC"
    )
    print(
        "selftest ok: extra features causal; metrics = 1 for a perfect score, ~chance for noise; partial IC removes momentum"
    )


def main(db: str) -> dict[tuple[str, int], dict[str, np.ndarray]]:
    import psycopg

    kept: dict[tuple[str, int], dict[str, np.ndarray]] = {}

    with psycopg.connect(db) as conn:
        p_nse, splits_nse = ro.load_panel(conn, FROM, LAST), ro.load_splits(conn)
        sc.use_kite_panel(ro)
        p_kite = ro.load_panel(conn, FROM, LAST)
    print(
        f"panels: Kite {p_kite.close.shape}, NSE raw {p_nse.close.shape}; folds judge {[f.year for f in FOLDS]}; cost per trade {100 * COST:.2f}%\n"
    )

    def prep(p: ro.Panel, splits: list, h: int) -> tuple[dict, pd.DataFrame]:
        feats = ro.features(p) | extra(p)
        ex = ro.excess(p, splits, h)
        ex.loc[np.array(ex.index, dtype="datetime64[D]") < START] = np.nan
        return feats, ex

    results: dict[str, list[dict[str, float]]] = {}
    plus = ro.FEATURES + ("mom12_1", "deliv60")
    variants = {
        "V0": ("kite", ro.FEATURES, 5),
        "V1": ("kite", plus, 5),
        "V2": ("kite", ro.FEATURES, 21),
        "V3": ("kite", plus, 21),
        "V0n": ("nse", ro.FEATURES, 5),
    }
    cache: dict[tuple[str, int], tuple[dict, pd.DataFrame]] = {}
    for name, (src, names, h) in variants.items():
        p, splits = (p_kite, []) if src == "kite" else (p_nse, splits_nse)
        if (src, h) not in cache:
            cache[(src, h)] = prep(p, splits, h)
        feats, ex = cache[(src, h)]
        ro.target = lambda p_, s_, kind, horizon, ex=ex: ex  # type: ignore[assignment]  the training set uses this study's masked target
        ro.KINDS["rel"] = names
        days = np.array(ex.index, dtype="datetime64[D]")
        for start in FOLDS:
            X, y = ro.training_set(p, feats, splits, start, h, "rel")
            model = ro.fit(X, y)
            inyear = (days >= np.datetime64(start)) & (
                days < np.datetime64(date(start.year + 1, 1, 1))
            )
            where = ex.notna() & pd.DataFrame(
                np.broadcast_to(inyear[:, None], ex.shape), index=ex.index, columns=ex.columns
            )
            mask = where.to_numpy()
            pf = {k: feats[k].to_numpy()[mask] for k in POOL}
            keep = np.all([np.isfinite(pf[k]) for k in POOL], axis=0)
            Xj, di, _ = ro._stack(feats, where, names)
            e = ex.to_numpy()[mask]
            s_model = model.predict_proba(Xj)[:, 1][keep]
            r = metrics(s_model, e[keep], di[keep])
            r["net"] = r["top5_edge"] - COST
            kept[(name, start.year)] = {
                "s": s_model,
                "e": e[keep],
                "d": days[di[keep]],
                "m": pf["mom12_1"][keep],
            }
            results.setdefault(name, []).append(r)
            if name in (
                "V0",
                "V2",
            ):  # the pool needs no fit: scored once per horizon on the same rows
                pool = (
                    pd.DataFrame(pf)
                    .assign(d=di)
                    .groupby("d")
                    .rank(pct=True)[list(POOL)]
                    .mean(axis=1)
                    .to_numpy()
                )
                pr = metrics(pool[keep], e[keep], di[keep])
                pr["net"] = pr["top5_edge"] - COST
                results.setdefault(f"POOL4@{h}", []).append(pr)
                kept[(f"POOL4@{h}", start.year)] = {
                    "s": pool[keep],
                    "e": e[keep],
                    "d": days[di[keep]],
                    "m": pf["mom12_1"][keep],
                }
            print(
                f"{name:4s} H{h:<2d} judge {start.year}: AUC {r['auc']:.4f}  top5 hit {100 * r['top5_hit']:.1f}%  edge {100 * r['top5_edge']:+.2f}%  net {100 * r['net']:+.2f}%  bot25 lag {100 * r['bot25_lag']:.1f}%  IC {r['ic']:+.4f}  rows {int(keep.sum())}",
                flush=True,
            )
    print("\nMEAN OVER 3 FOLDS [per fold 2022 2023 2024]")
    for k, rs in results.items():
        f = lambda key, rs=rs: float(np.mean([x[key] for x in rs]))  # noqa: E731
        print(
            f"  {k:8s} AUC {f('auc'):.4f} [{' '.join(f'{x["auc"]:.4f}' for x in rs)}]  top5 hit {100 * f('top5_hit'):.1f}%  edge {100 * f('top5_edge'):+.2f}%  "
            f"net/trade {100 * f('net'):+.2f}% [{' '.join(f'{100 * x["net"]:+.2f}' for x in rs)}]  bot25 lag {100 * f('bot25_lag'):.1f}%  IC {f('ic'):+.4f} [{' '.join(f'{x["ic"]:+.4f}' for x in rs)}]"
        )
    return kept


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
        attribution(main(a.db))
