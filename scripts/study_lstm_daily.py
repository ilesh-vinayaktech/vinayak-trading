# ruff: noqa: E501
"""LSTM on daily bars vs the product's gradient-boosting rise odds (2026-11-22). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
DEV DATA ONLY: bars before 2025-01-01; the 2025-26 holdout is NOT read. The product, its tables and model files are not touched.
Same panel (Kite adjusted), target ('rel' = beats the median liquid stock over H sessions, masked before 2019-10-15), walk-forward folds (judge 2022 / 2023 / 2024, train rows end >= 2H+10 days before), judged rows and metrics as study_rise_odds_upgrade.py.
Input: the last 60 daily bars of the stock, 5 channels: 1-day return, return less the day's median stock, (high-low)/close, close location in the day's range, log(volume / 20-day mean volume). No other stocks, no delivery, no hand-made features: that is the point of a sequence model.
Net: 1 LSTM layer, 32 units, dropout 0.2, linear head, BCE, Adam 1e-3, weight decay 1e-4, batch 1024, 200k random training rows per epoch, max 6 epochs, early stop on the AUC of the LAST 15% of the training days (a gap of 2H+10 days kept), best epoch kept. 2 seeds, probabilities averaged. NO tuning on any judged year.
Compared on the same rows with: V0 (the product's 21-feature gradient boosting) and POOL4 (no-fit rank pool of mom12_1, deliv60, -r5, d52h). Horizons H=5 and H=21.
Reading (frozen): the LSTM is worth keeping over V0 only if its AUC AND mean daily rank IC are higher in >= 2 of 3 folds AND the paired monthly-clustered IC difference LSTM-V0 has |t| >= 2 in its favour. Against POOL4 the same rule. Partial IC given 12-1 momentum > 0.01 is needed to claim it learned something beyond momentum. Anything else is FAIL: deep sequence models add nothing here.
usage: study_lstm_daily.py [--db URL] | --selftest   (run with: uv run --with torch ...)"""

import argparse
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_common as sc
import study_rise_odds_upgrade as ru

from algo.market import rise_odds as ro

SEQ = 60
SEEDS = (0, 1)
EPOCHS, PER_EPOCH, BATCH = 6, 200_000, 1024
START, FOLDS, COST, POOL = ru.START, ru.FOLDS, ru.COST, ru.POOL


def channels(p: ro.Panel) -> np.ndarray:
    """(days, stocks, 5) float32, each known at the day's close; NaN where the bar or its history is missing."""
    c, h, lo, v = p.close, p.high, p.low, p.volume
    r1 = (c / c.shift(1) - 1).clip(-0.25, 0.25)
    rng = (h - lo) / c
    loc = (c - lo) / (h - lo).replace(0, np.nan) - 0.5
    vr = np.log(v / v.rolling(20, min_periods=15).mean().replace(0, np.nan)).clip(-3, 3)
    return np.stack(
        [
            r1.to_numpy(),
            r1.sub(r1.median(axis=1), axis=0).to_numpy(),
            rng.to_numpy(),
            loc.to_numpy(),
            vr.to_numpy(),
        ],
        axis=-1,
    ).astype("float32")


def window_ok(ch: np.ndarray) -> np.ndarray:
    """True where all SEQ days ending at t are finite for the stock."""
    good = np.isfinite(ch).all(axis=-1).astype("int32")
    cs = np.cumsum(good, axis=0)
    full = cs.copy()
    full[SEQ:] = cs[SEQ:] - cs[:-SEQ]
    return full >= SEQ


def make_net(seed: int):  # type: ignore[no-untyped-def]
    import torch
    from torch import nn

    torch.manual_seed(seed)

    class Net(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.lstm = nn.LSTM(5, 32, batch_first=True)
            self.drop = nn.Dropout(0.2)
            self.head = nn.Linear(32, 1)

        def forward(self, x):  # type: ignore[no-untyped-def]
            out, _ = self.lstm(x)
            return self.head(self.drop(out[:, -1])).squeeze(-1)

    return Net()


def gather(F, t, s):  # type: ignore[no-untyped-def]
    """Windows (n, SEQ, 5) for day positions t, stock positions s (torch tensors)."""
    import torch

    idx = t[:, None] + torch.arange(-SEQ + 1, 1)
    return F[idx, s[:, None]]


def predict(net, F, t, s) -> np.ndarray:  # type: ignore[no-untyped-def]
    import torch

    net.eval()
    out = []
    with torch.no_grad():
        for i in range(0, len(t), 8192):
            tt, ss = torch.from_numpy(t[i : i + 8192]), torch.from_numpy(s[i : i + 8192])
            out.append(torch.sigmoid(net(gather(F, tt, ss))).numpy())
    return np.concatenate(out)


def train_lstm(F, t, s, y, vt, vs, vy, seed: int):  # type: ignore[no-untyped-def]
    """Train on rows (t, s, y); keep the epoch with the best AUC on the validation rows."""
    import torch
    from torch import nn

    net = make_net(seed)
    opt = torch.optim.Adam(net.parameters(), lr=1e-3, weight_decay=1e-4)
    lossf = nn.BCEWithLogitsLoss()
    rng = np.random.default_rng(seed)
    best, state, bad = -1.0, None, 0
    for ep in range(EPOCHS):
        net.train()
        pick = rng.choice(len(t), min(PER_EPOCH, len(t)), replace=False)
        for i in range(0, len(pick), BATCH):
            b = pick[i : i + BATCH]
            xb = gather(F, torch.from_numpy(t[b]), torch.from_numpy(s[b]))
            loss = lossf(net(xb), torch.from_numpy(y[b]).float())
            opt.zero_grad()
            loss.backward()
            opt.step()
        auc = float(roc_auc_score(vy, predict(net, F, vt, vs)))
        print(f"      seed {seed} epoch {ep + 1}: val AUC {auc:.4f}", flush=True)
        if auc > best:
            best, bad = auc, 0
            state = {k: v.clone() for k, v in net.state_dict().items()}
        else:
            bad += 1
            if bad >= 2:
                break
    net.load_state_dict(state)
    return net


def selftest() -> None:
    import torch

    global EPOCHS
    rng = np.random.default_rng(0)
    T, S = 200, 40
    c = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (T, S)), axis=0)))
    v = pd.DataFrame(rng.uniform(1e5, 2e5, (T, S)))
    p = ro.Panel(c * 1.01, c * 0.99, c, v, v * 0.5)
    ch = channels(p)
    part = ro.Panel(*(x.iloc[:150] for x in (p.high, p.low, p.close, p.volume, p.delivery)))
    assert np.allclose(channels(part)[149], ch[149], equal_nan=True), "channels must not look ahead"
    ok = window_ok(ch)
    assert not ok[:SEQ].any() and ok[SEQ + 20 :].all(), "window needs SEQ finite days"
    F = torch.from_numpy(
        np.nan_to_num(
            (ch - np.nanmean(ch.reshape(-1, 5), 0)) / np.nanstd(ch.reshape(-1, 5), 0)
        ).astype("float32")
    )
    t = np.repeat(np.arange(SEQ + 20, T), S)
    s = np.tile(np.arange(S), T - SEQ - 20)
    w = gather(F, torch.from_numpy(t), torch.from_numpy(s))
    y = (w[:, :, 0].mean(1) > 0).numpy().astype("int8")  # planted: sign of the window's mean return
    h = len(t) // 5
    EPOCHS = 80
    net = train_lstm(F, t[h:], s[h:], y[h:], t[:h], s[:h], y[:h], 0)
    assert roc_auc_score(y[:h], predict(net, F, t[:h], s[:h])) > 0.8, (
        "net should learn a planted signal"
    )
    print("selftest ok: channels causal, window mask right, LSTM learns a planted signal")


def main(db: str) -> None:
    import psycopg
    import torch

    torch.set_num_threads(6)
    with psycopg.connect(db) as conn:
        sc.use_kite_panel(ro)
        p = ro.load_panel(conn, ru.FROM, ru.LAST)
    days = np.array(p.close.index, dtype="datetime64[D]")
    ch = channels(p)
    ok_win = window_ok(ch)
    early = ch[days < np.datetime64("2021-12-01")].reshape(-1, 5)
    mu, sd = np.nanmean(early, axis=0), np.nanstd(early, axis=0)
    F = torch.from_numpy(np.nan_to_num((ch - mu) / sd).astype("float32"))
    feats = ro.features(p) | ru.extra(p)
    print(
        f"panel {p.close.shape}; windows {SEQ}x5; seeds {SEEDS}; folds {[f.year for f in FOLDS]}\n"
    )
    kept: dict[tuple[str, int], dict[str, np.ndarray]] = {}
    results: dict[str, list[dict[str, float]]] = {}
    for h in (5, 21):
        ex = ro.excess(p, [], h)
        ex.loc[days < START] = np.nan
        exn = ex.to_numpy()
        ro.target = lambda p_, s_, kind, horizon, ex=ex: ex  # type: ignore[assignment]  V0 trains on this study's masked target
        ro.KINDS["rel"] = ro.FEATURES
        for fold in FOLDS:
            cutoff = np.datetime64(fold - timedelta(days=2 * h + 10))
            ti, si = np.nonzero(np.isfinite(exn) & ok_win & (days < cutoff)[:, None])
            yy = (exn[ti, si] > 0).astype("int8")
            vcut = days[ti][
                int(0.85 * len(ti))
            ]  # last 15% of the training days validate; a gap of 2h+10 days is dropped
            tr = days[ti] < vcut - np.timedelta64(2 * h + 10, "D")
            va = days[ti] >= vcut
            print(
                f"H{h} judge {fold.year}: train rows {int(tr.sum())}, validation rows {int(va.sum())}",
                flush=True,
            )
            nets = [train_lstm(F, ti[tr], si[tr], yy[tr], ti[va], si[va], yy[va], k) for k in SEEDS]
            inyear = (days >= np.datetime64(fold)) & (
                days < np.datetime64(date(fold.year + 1, 1, 1))
            )
            where = np.isfinite(exn) & inyear[:, None]
            pf = {k: feats[k].to_numpy()[where] for k in POOL}
            di, sj = np.nonzero(where)
            keep = np.all([np.isfinite(pf[k]) for k in POOL], axis=0) & ok_win[di, sj]
            e, dk, mk = exn[where][keep], days[di][keep], pf["mom12_1"][keep]
            s_lstm = np.mean([predict(n, F, di[keep], sj[keep]) for n in nets], axis=0)
            X, y0 = ro.training_set(p, feats, [], fold, h, "rel")
            gb = ro.fit(X, y0)
            Xj, _, _ = ro._stack(
                feats, pd.DataFrame(where, index=ex.index, columns=ex.columns), ro.FEATURES
            )
            s_gb = gb.predict_proba(Xj)[:, 1][keep]
            pool = (
                pd.DataFrame(pf)
                .assign(d=di)
                .groupby("d")
                .rank(pct=True)[list(POOL)]
                .mean(axis=1)
                .to_numpy()[keep]
            )
            for name, score in ((f"LSTM@{h}", s_lstm), (f"V0@{h}", s_gb), (f"POOL4@{h}", pool)):
                r = ru.metrics(score, e, di[keep])
                r["net"] = r["top5_edge"] - COST
                results.setdefault(name, []).append(r)
                kept[(name, fold.year)] = {"s": score, "e": e, "d": dk, "m": mk}
                print(
                    f"  {name:9s} AUC {r['auc']:.4f}  top5 hit {100 * r['top5_hit']:.1f}%  edge {100 * r['top5_edge']:+.2f}%  net {100 * r['net']:+.2f}%  IC {r['ic']:+.4f}  rows {int(keep.sum())}",
                    flush=True,
                )
    print("\nMEAN OVER 3 FOLDS [2022 2023 2024]")
    for k, rs in results.items():
        f = lambda key, rs=rs: float(np.mean([x[key] for x in rs]))  # noqa: E731
        print(
            f"  {k:9s} AUC {f('auc'):.4f} [{' '.join(f'{x["auc"]:.4f}' for x in rs)}]  net/trade {100 * f('net'):+.2f}%  IC {f('ic'):+.4f} [{' '.join(f'{x["ic"]:+.4f}' for x in rs)}]"
        )
    ds = {n: pd.concat([ru.day_stats(kept[(n, f.year)]) for f in FOLDS]) for n in results}
    print("\nATTRIBUTION vs 12-1 momentum")
    for n, s in ds.items():
        print(
            f"  {n:9s} IC {s['ic'].mean():+.4f}  momentum {s['mom'].mean():+.4f}  partial {s['part'].mean():+.4f}  comb {s['comb'].mean():+.4f}  corr(score, mom) {s['corr_sm'].mean():+.2f}"
        )
    print("\nPAIRED (mean daily IC difference, t over calendar months)")
    for h in (5, 21):
        for a, b in ((f"LSTM@{h}", f"V0@{h}"), (f"LSTM@{h}", f"POOL4@{h}")):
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
