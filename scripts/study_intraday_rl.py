# ruff: noqa: E501, E741
"""Offline reinforcement learning on 5-minute intraday bars (long only, 98 stocks with median turnover >= Rs 100 cr, 1000 shares per entry, per-order rupee costs of `intraday_lib.leg_charges` + slippage).

MDP (one stock-day is one episode). Decision at the CLOSE of 5-minute slot t (t = 3..70, 09:35..15:10); action a = the position to hold over the next bar: 0 flat, 1 long. Entry is at the open of slot t+1, an exit likewise.
At most ONE entry per stock per day (after a sale the episode ends); entries only at t <= 60 (14:20); a position is closed by the decision at t = 70 (forced).
Reward of a decision = 100 * ln(O[t+2] / O[t+1]) if a = 1, minus the round-trip legs as they happen (entry leg when a goes 0 -> 1, exit leg 1 -> 0), in percent.
State = 34 registered intraday features (intraday_lib) + position (p), unrealised move since entry in ATRs, bars held. No discounting (finite horizon).
Learner: fitted Q iteration (K rounds, y = r + max_a' Q_prev(s', a')), Q = HistGradientBoostingRegressor on [state, action]. Data = random BEHAVIOR episodes (70% enter at a random slot and leave at a random later slot, 30% stay out) drawn from the TRAINING days only;
the policy never saw its own actions, which is what lets one pass of historical data train it.
Evaluation = greedy policy on every stock-day of the test year: enter when Q(s,1) > Q(s,0) while flat, sell when Q(s,0) > Q(s,1) while long. Walk-forward folds as the other intraday studies: test 2022 / 2023 / 2024, trained on 2019 up to the end of the year before. Holdout 2025-26 NOT read.
Views reported: ALL entries; CAP 1 and CAP 5 per day (the earliest entry slot of the day first, ties by the largest Q advantage -- decided at the slot, no look-ahead); the random BEHAVIOR policy as the baseline; with --control the same pipeline trained on SHUFFLED rewards.
PRE-REGISTERED PASS BAR (written 2026-11-21 before the first run): pooled over the three test years, net per rupee bought > 0 with the 95% day-block bootstrap CI excluding zero, AND net > 0 in at least 2 of the 3 test years, AND at least 1,000 positions, AND above the random behavior baseline, AND (when run) above the shuffled-reward control. For ALL / CAP 1 / CAP 5 separately; no change after seeing the numbers (K, learner, features fixed here).
usage: study_intraday_rl.py [--k 10] [--rows 1500000] [--seeds 5] [--control] [--liq] [--min-turnover-cr 0 = all stocks] [--out docs/intraday-rl-results.csv]
ALL-STOCKS RUN (2026-11-21, written before it): 395 stocks (min-turnover 0), --liq (last-hour traded value added as a state feature: the cost of 1000 shares depends on it), 5 seeds, control on seed 0 only. The bar above applies to EACH seed; a view REPLICATES only if it passes in at least 4 of the 5 seeds."""

import argparse
import time
from pathlib import Path

import numpy as np
import pandas as pd
from intraday_lib import features, prepare
from sklearn.ensemble import HistGradientBoostingRegressor
from study_intraday_scale import summarise

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "intraday5m"
FEATS = [
    "ret_5m",
    "ret_15m",
    "ret_30m",
    "ret_60m",
    "ret_open_pct",
    "gap_atr",
    "vwap_dist_pct",
    "vwap_slope_pct",
    "orb15_high_dist_pct",
    "orb15_low_dist_pct",
    "orb30_high_dist_pct",
    "orb30_low_dist_pct",
    "prev_high_dist_pct",
    "prev_low_dist_pct",
    "dist_day_high_pct",
    "dist_day_low_pct",
    "range_pos_day",
    "day_range_atr",
    "relvol_cum",
    "relvol_bar",
    "rsi_7",
    "rsi_14",
    "ema_9_21_pct",
    "macd_hist_pct",
    "bb_pctb",
    "atr_pct_14",
    "adx_14",
    "stoch_k_14",
    "cci_20",
    "bar_close_pos",
    "daily_sma20_dist_pct",
    "daily_atr_pct",
    "mins_since_open",
    "prev_day_ret_pct",
]
S0, S1, LASTENTRY, SHARES = 3, 70, 60, 1000
FOLDS = [(2022, "2021-12-31"), (2023, "2022-12-31"), (2024, "2023-12-31")]


def charges_frac(v: np.ndarray, sell: bool) -> np.ndarray:
    brok, exch, sebi = np.minimum(0.0003 * v, 20.0), 0.0000307 * v, 1e-6 * v
    return (
        brok + exch + sebi + 0.18 * (brok + exch + sebi) + (0.00025 * v if sell else 0.00003 * v)
    ) / v


def cost_arrays(
    O: np.ndarray, C: np.ndarray, V: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fraction of the order value an entry (cb) / exit (cs) DECIDED at slot t costs: charges + slippage (5 bps + 5 bps per 1% of the last hour's traded value), order = 1000 shares at the next open."""
    tv = np.cumsum(C * V, 1)
    t60 = tv - np.concatenate([np.zeros((tv.shape[0], 12)), tv[:, :-12]], 1)
    v = SHARES * np.concatenate([O[:, 1:], O[:, -1:]], 1)
    slip = np.minimum(5 + 500 * v / np.maximum(t60, 1.0), 1000) / 1e4
    return (
        (charges_frac(v, False) + slip).astype("float32"),
        (charges_frac(v, True) + slip).astype("float32"),
        t60,
    )


def load(ids: list[int], liq: bool) -> list[dict]:
    """Per stock: small arrays in memory, the (days x 68 slots x features) float16 matrix on disk (data/intraday5m_rl, memory-mapped) so 395 stocks fit in RAM. liq adds log10 of the last hour's traded value (Rs) as a feature."""
    out = []
    tmp = CACHE.parent / "intraday5m_rl"
    tmp.mkdir(exist_ok=True)
    for i in ids:
        O, H, L, C, V, days = prepare(np.load(CACHE / f"{i}.npz"))
        F = features(O, H, L, C, V)
        cb, cs, t60 = cost_arrays(O, C, V)
        f = tmp / f"{i}{'L' if liq else ''}.npy"
        if not f.exists():
            cols = [F[k][:, S0 : S1 + 1] for k in FEATS] + (
                [np.log10(np.maximum(t60, 1.0))[:, S0 : S1 + 1]] if liq else []
            )
            np.save(f, np.clip(np.stack(cols, 2), -3e4, 3e4).astype("float16"))
        out.append(
            {
                "iid": i,
                "F": np.load(f, mmap_mode="r"),
                "O": O.astype("float32"),
                "C": C.astype("float32"),
                "atr": F["atr_pct_14"].astype("float32"),
                "cb": cb,
                "cs": cs,
                "days": days,
            }
        )
    return out


def state(Fm: np.ndarray, p: np.ndarray, unreal_: np.ndarray, held: np.ndarray) -> np.ndarray:
    return np.column_stack([Fm.astype("float32"), unreal_, held, p]).astype("float32")


def unreal(C: np.ndarray, entry: np.ndarray, atr: np.ndarray) -> np.ndarray:
    return (100 * np.log(C / entry) / np.where(atr > 0, atr, np.nan)).astype("float32")


def behavior_plan(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    has = rng.random(n) < 0.7
    e = rng.integers(S0, LASTENTRY + 1, n)
    x = e + 1 + (rng.random(n) * (S1 - e)).astype(int)
    return has, e, x


def training_rows(
    stocks: list[dict], train_end: str, rows: int, rng: np.random.Generator
) -> tuple[np.ndarray, ...]:
    per = max(1, rows // 30 // len(stocks))  # ~30 decisions per episode
    X, A, R, Xn, T, NF = [], [], [], [], [], []
    for s in stocks:
        ok = np.flatnonzero(s["days"] <= np.datetime64(train_end))
        if len(ok) < 100:
            continue
        d = rng.choice(ok, per)
        has, e, x = behavior_plan(rng, per)
        O, C, atr, cb, cs, F = s["O"], s["C"], s["atr"], s["cb"], s["cs"], s["F"]
        for t in range(S0, S1 + 1):
            flat = (t <= LASTENTRY) & ((~has) | (t <= e))
            pos = has & (t > e) & (t <= x)
            for m, is_pos in ((flat, False), (pos, True)):
                i = np.flatnonzero(m)
                if not len(i):
                    continue
                dd, ee, xx = d[i], e[i], x[i]
                a = ((t < xx) if is_pos else (has[i] & (t == ee))).astype(int)
                entry = O[dd, ee + 1] if is_pos else O[dd, t + 1]
                cur = state(
                    F[dd, t - S0],
                    np.full(len(i), is_pos),
                    unreal(C[dd, t], entry, atr[dd, t]) if is_pos else np.zeros(len(i)),
                    (t - ee) if is_pos else np.zeros(len(i)),
                )
                lr = 100 * np.log(O[dd, t + 2] / O[dd, t + 1])
                r = (
                    a * lr
                    - 100 * ((not is_pos) & (a == 1)) * cb[dd, t]
                    - 100 * (is_pos & (a == 0)) * cs[dd, t]
                )
                term = (a == 0) & (is_pos | (t == LASTENTRY))
                tn = min(t + 1, S1)
                if is_pos:
                    entry_n, held_n = entry, (t + 1 - ee)
                else:
                    entry_n, held_n = O[dd, t + 1], np.ones(len(i))
                nxt = state(
                    F[dd, tn - S0],
                    a,
                    np.where(a == 1, unreal(C[dd, tn], entry_n, atr[dd, tn]), 0.0),
                    np.where(a == 1, held_n, 0.0),
                )
                X.append(cur)
                A.append(a)
                R.append(r)
                Xn.append(nxt)
                T.append(term)
                NF.append(np.full(len(i), t + 1 == S1))
    cat = np.concatenate
    return (
        cat(X),
        cat(A).astype("float32"),
        np.nan_to_num(cat(R).astype("float32")),
        cat(Xn),
        cat(T),
        cat(NF),
    )


def fqi(
    X: np.ndarray,
    A: np.ndarray,
    R: np.ndarray,
    Xn: np.ndarray,
    T: np.ndarray,
    NF: np.ndarray,
    k: int,
    seed: int = 0,
) -> HistGradientBoostingRegressor:
    XA = np.column_stack([X, A])
    n0, n1 = (
        np.column_stack([Xn, np.zeros(len(Xn), "float32")]),
        np.column_stack([Xn, np.ones(len(Xn), "float32")]),
    )
    y, model = R.copy(), None
    for _ in range(k):
        if model is not None:
            q0, q1 = model.predict(n0), model.predict(n1)
            y = R + np.where(T, 0.0, np.where(NF, q0, np.maximum(q0, q1)))
        model = HistGradientBoostingRegressor(
            max_iter=80,
            max_depth=6,
            learning_rate=0.1,
            min_samples_leaf=300,
            l2_regularization=2.0,
            random_state=seed,
        ).fit(XA, y)
    return model


def q_pair(model: HistGradientBoostingRegressor, st: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    z = np.zeros((len(st), 1), "float32")
    return model.predict(np.hstack([st, z])), model.predict(np.hstack([st, z + 1]))


def trades_from(
    stocks: list[dict],
    year: int,
    model: HistGradientBoostingRegressor | None,
    rng: np.random.Generator,
) -> pd.DataFrame:
    """Greedy policy (model) or the random behavior policy (model None) on every stock-day of `year`."""
    sel = [(s, np.flatnonzero(pd.DatetimeIndex(s["days"]).year == year)) for s in stocks]
    F = np.concatenate([s["F"][d] for s, d in sel])
    O, C, atr, cb, cs = (
        np.concatenate([s[k][d] for s, d in sel]) for k in ("O", "C", "atr", "cb", "cs")
    )
    date = np.concatenate([s["days"][d] for s, d in sel])
    iid = np.concatenate([np.full(len(d), s["iid"]) for s, d in sel])
    n = len(F)
    ar = np.arange(n)
    e, x, adv = np.full(n, -1), np.full(n, -1), np.zeros(n, "float32")
    if model is None:
        has, e0, x0 = behavior_plan(rng, n)
        e, x = np.where(has, e0, -1), np.where(has, x0, -1)
    else:
        for t in range(S0, S1 + 1):
            i = np.flatnonzero((e < 0) & (t <= LASTENTRY))
            if len(i):
                q0, q1 = q_pair(
                    model, state(F[i, t - S0], np.zeros(len(i)), np.zeros(len(i)), np.zeros(len(i)))
                )
                go = q1 > q0
                e[i[go]], adv[i[go]] = t, (q1 - q0)[go]
            i = np.flatnonzero((e >= 0) & (e < t) & (x < 0))
            if len(i):
                if t == S1:
                    x[i] = t
                else:
                    q0, q1 = q_pair(
                        model,
                        state(
                            F[i, t - S0],
                            np.ones(len(i)),
                            unreal(C[i, t], O[i, e[i] + 1], atr[i, t]),
                            t - e[i],
                        ),
                    )
                    x[i[q0 > q1]] = t
    k = (e >= 0) & (x > e)
    a, ee, xx = ar[k], e[k], x[k]
    pe, px = O[a, ee + 1], O[a, xx + 1]
    buy, sell = SHARES * pe, SHARES * px
    cost = buy * cb[a, ee] + sell * cs[a, xx]
    return pd.DataFrame(
        {
            "date": date[k],
            "iid": iid[k],
            "slot": ee,
            "adv": adv[k],
            "buy_value": buy,
            "gross": sell - buy,
            "cost": cost,
            "net": sell - buy - cost,
            "held": xx - ee,
            "ntr": 1,
        }
    )


def cap(t: pd.DataFrame, n: int) -> pd.DataFrame:
    return (
        t.sort_values(["date", "slot", "adv"], ascending=[True, True, False])
        .groupby("date")
        .head(n)
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--rows", type=int, default=1_500_000)
    ap.add_argument(
        "--seeds",
        type=int,
        default=1,
        help="number of seeds (0..n-1); each one re-draws the behavior episodes and the learner's randomness",
    )
    ap.add_argument(
        "--control", action="store_true", help="also train on shuffled rewards (first seed only)"
    )
    ap.add_argument(
        "--liq", action="store_true", help="add the last hour's traded value as a state feature"
    )
    ap.add_argument("--n-stocks", type=int, default=0)
    ap.add_argument("--min-turnover-cr", type=float, default=100.0)
    ap.add_argument("--out", default=str(ROOT / "docs" / "intraday-rl-results.csv"))
    a = ap.parse_args()
    t0 = time.time()
    ids = sorted(int(p.stem) for p in CACHE.glob("*.npz"))
    if a.min_turnover_cr:
        ids = [
            i
            for i in ids
            if (lambda z: np.median(np.nansum(z["c"] * z["v"], 1)) / 1e7)(
                np.load(CACHE / f"{i}.npz")
            )
            >= a.min_turnover_cr
        ]
    if a.n_stocks:
        ids = ids[: a.n_stocks]
    stocks = load(ids, a.liq)
    print(f"{len(stocks)} stocks loaded, {time.time() - t0:.0f}s", flush=True)
    yrs = [f"net_{y}" for y, _ in FOLDS]
    all_rows: list[dict] = []
    for seed in range(a.seeds):
        rng = np.random.default_rng(seed)
        parts: dict[str, list[pd.DataFrame]] = {}
        for year, train_end in FOLDS:
            X, A, R, Xn, T, NF = training_rows(stocks, train_end, a.rows, rng)
            print(
                f"=== seed {seed} fold {year}: {len(X):,} training decisions, mean reward {R.mean():+.4f}%; {time.time() - t0:.0f}s",
                flush=True,
            )
            runs = {"model": R} | (
                {"control": rng.permutation(R)} if a.control and seed == 0 else {}
            )
            for name, RR in runs.items():
                m = fqi(X, A, RR, Xn, T, NF, a.k, seed)
                t = trades_from(stocks, year, m, rng)
                for lab, x in (
                    (f"{name}_all", t),
                    (f"{name}_cap1", cap(t, 1)),
                    (f"{name}_cap5", cap(t, 5)),
                ):
                    parts.setdefault(lab, []).append(x)
                print(
                    f"  {name}: {len(t):,} entries, net {100 * t['net'].sum() / max(t['buy_value'].sum(), 1):+.3f}%; {time.time() - t0:.0f}s",
                    flush=True,
                )
            parts.setdefault("behavior_random", []).append(trades_from(stocks, year, None, rng))
            del X, A, R, Xn, T, NF
        res = []
        for lab, ps in parts.items():
            r = pd.concat(ps)
            if r.empty:  # a policy that never entered: nothing to summarise
                continue
            r["date"] = pd.to_datetime(r["date"])
            res.append({"seed": seed, "view": lab, **summarise(r)})
        res = pd.DataFrame(res)
        base = res.loc[res.view == "behavior_random", "net_pct"].iloc[
            0
        ]  # the random policy always trades

        def verdict(r: pd.Series, res: pd.DataFrame = res, base: float = base) -> str:
            if r["view"] == "behavior_random" or r["view"].startswith("control"):
                return ""
            c = res.loc[res.view == r["view"].replace("model", "control"), "net_pct"]
            ok = (
                r["ci_lo"] > 0
                and (r[yrs] > 0).sum() >= 2
                and r["positions"] >= 1000
                and r["net_pct"] > base
                and (c.empty or r["net_pct"] > c.iloc[0])
            )
            return "PASS" if ok else "FAIL"

        res["verdict"] = res.apply(verdict, axis=1)
        all_rows += res.to_dict("records")
        pd.DataFrame(all_rows).to_csv(a.out, index=False, float_format="%.4f")
        print(
            f"\n--- seed {seed} ---\n{'view':<18}{'pos':>8}{'/day':>6}{'Rs lakh':>8}{'gross%':>8}{'cost%':>7}{'net%':>8}  {'95% CI':<17}{'win%':>5}{'min':>5}  2022 2023 2024  verdict"
        )
        for _, r in res.iterrows():
            print(
                f"{r['view']:<18}{r['positions']:>8,}{r['per_day']:>6.1f}{r['avg_value_lakh']:>8.1f}{r['gross_pct']:>+8.3f}{r['cost_pct']:>7.3f}{r['net_pct']:>+8.3f}  [{r['ci_lo']:+.3f},{r['ci_hi']:+.3f}]{r['win_pct']:>5.0f}{r['held_min']:>5.0f}  {' '.join(f'{r[y]:+.2f}' for y in yrs)}  {r['verdict']}",
                flush=True,
            )
    d = pd.DataFrame(all_rows)
    print(
        "\n=== across seeds (model views): seeds passing the bar / seeds with net > 0 / mean net %"
    )
    for v in ("model_all", "model_cap1", "model_cap5"):
        x = d[d.view == v]
        print(
            f"  {v:<12} pass {int((x.verdict == 'PASS').sum())}/{len(x)}   net>0 {int((x.net_pct > 0).sum())}/{len(x)}   mean net {x.net_pct.mean():+.3f}%   by seed {' '.join(f'{n:+.2f}' for n in x.net_pct)}"
        )
    print(f"\ntotal {time.time() - t0:.0f}s; written {a.out}")


if __name__ == "__main__":
    main()
