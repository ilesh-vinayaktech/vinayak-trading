# ruff: noqa: E501, E731, E741
"""Opening range breakout on intraday bars (replaces the daily ORB proxy of study_behaviours.py). RESEARCH ONLY, dev data 2019-2024 (cache ends 2024-12-31; the holdout is not read).

Data: data/intraday5m/*.npz, the 1-minute history aggregated to 5-minute bars (days x 75, slot 0 = 09:15), 395 liquid stocks. An opening range of 5/15/30 minutes (1/3/6 slots) is EXACT from
these bars (the 1m high/low of a window is the max/min of its 5m highs/lows); 1m would only move a fill by < 5 minutes.
Signal: after the range closes, the FIRST 5-minute CLOSE above the range high (up break) or below the range low (down break), read up to 14:30. Entry = next bar's open, exit = 15:10 open (MIS, flat).
A 'with' trade follows the break (long on up, short on down); a 'fade' trade takes the opposite side. Up and down breaks of one day are separate trades.
Benchmark (time-matched): the mean, over all stocks that day, of the same entry-slot -> 15:10 return; excess = side * (g - bench). net = excess - cost. Cost: the owner's intraday charge list
+ slippage (5 bps + 5 bps per 1% of the last hour's traded value) both legs, order Rs 1,00,000.
Test: one-sided, mean per DAY, Newey-West (lag 5), Benjamini-Hochberg across all variants x windows x with/fade. LEAD = q < 0.05 and net > 0. yrs+ = years with positive net.
Ablation: OR width vs yesterday's range (narrow < 0.25, wide > 0.5), OR volume vs its 20-day mean (> 1.5), gap (> 0.5%) aligned with / against the break.
usage: study_orb_5m.py | --selftest"""

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intraday_lib import _slip, intraday_charges, prepare
from study_behaviours import bh_q, nw_mean_p

warnings.filterwarnings("ignore", category=RuntimeWarning)
CACHE = Path(__file__).resolve().parent.parent / "data" / "intraday5m"
ORDER, LAST, EXIT = (
    100_000.0,
    62,
    71,
)  # last signal slot (close 14:30); exit at the open of slot 71 (15:10)
WINDOWS = (1, 3, 6)


def events(O, H, L, C, V, nor: int) -> dict[str, dict[str, np.ndarray]]:  # type: ignore[no-untyped-def]
    """First up break and first down break per day for an opening range of `nor` slots. Row d uses only bars of day d up to the signal bar, and earlier days."""
    orh, orl = H[:, :nor].max(1), L[:, :nor].min(1)
    ok = (np.arange(75)[None, :] >= nor) & (np.arange(75)[None, :] <= LAST)
    out = {}
    pc = np.r_[np.nan, C[:-1, -1]]  # yesterday's close
    prng = np.r_[np.nan, ((H.max(1) - L.min(1)) / C[:, -1])[:-1]]
    orv = V[:, :nor].sum(1)
    orv20 = pd.Series(orv).shift(1).rolling(20, min_periods=10).mean().to_numpy()
    width = (orh - orl) / orl
    back = np.arange(12)[None, :]
    for name, hit in (("up", (C > orh[:, None]) & ok), ("dn", (C < orl[:, None]) & ok)):
        d = np.nonzero(hit.any(1))[0]
        s = hit.argmax(1)[d]
        idx = np.maximum(s[:, None] - back, 0)
        out[name] = dict(
            d=d,
            s=s,
            g=O[d, EXIT] / O[d, s + 1] - 1,
            wr=width[d] / prng[d],
            vr=orv[d] / orv20[d],
            gap=O[d, 0] / pc[d] - 1,
            t60=(C[d[:, None], idx] * V[d[:, None], idx]).sum(1),
            ok=orv[d] > 0,
        )
    return out


def variants(ev: dict, side: int) -> dict[str, tuple[dict, int]]:
    """name -> (events passing the condition, trade sign). side +1 = with the break, -1 = fade."""
    out: dict[str, list] = {}
    for k, sg in (("up", 1), ("dn", -1)):
        e = ev[k]
        al, big = np.sign(e["gap"]) == sg, np.abs(e["gap"]) > 0.005
        conds = {
            "base": np.ones(len(e["d"]), bool),
            "narrow OR": e["wr"] < 0.25,
            "wide OR": e["wr"] > 0.5,
            "high OR volume": e["vr"] > 1.5,
            "gap aligned": big & al,
            "gap against": big & ~al,
        }
        for n, m in conds.items():
            m = m & e["ok"]
            out.setdefault(n, []).append(({f: v[m] for f, v in e.items()}, sg * side))
    return out  # type: ignore[return-value]


def run(stocks: list, ncal: int, cal_idx: list[np.ndarray]) -> list[dict]:  # type: ignore[no-untyped-def]
    """stocks: list of (O,H,L,C,V); cal_idx[i]: calendar index of stock i's days. One row per (window, with/fade, variant)."""
    sumG, cnt = np.zeros((ncal, LAST + 1)), np.zeros((ncal, LAST + 1))
    for (O, *_), ci in zip(stocks, cal_idx, strict=True):
        G = O[:, [EXIT]] / O[:, 1 : LAST + 2] - 1
        ok = np.isfinite(G)
        sumG[ci] += np.where(ok, G, 0)
        cnt[ci] += ok
    bench = sumG / np.maximum(cnt, 1)
    rows = []
    for nor in WINDOWS:
        acc: dict[tuple, list] = {}
        for (O, H, L, C, V), ci in zip(stocks, cal_idx, strict=True):
            ev = events(O, H, L, C, V, nor)
            for side, label in ((1, "with"), (-1, "fade")):
                for name, parts in variants(ev, side).items():
                    for e, sg in parts:
                        if len(e["d"]) == 0:
                            continue
                        cost = intraday_charges(ORDER) + 2 * np.array(
                            [_slip(ORDER, t) / ORDER for t in e["t60"]]
                        )
                        ex = sg * (e["g"] - bench[ci[e["d"]], e["s"]])
                        acc.setdefault((label, name), []).append(
                            pd.DataFrame({"day": ci[e["d"]], "ex": ex, "net": ex - cost})
                        )
        for (label, name), parts in acc.items():
            a = pd.concat(parts)
            dn = a.groupby("day")["net"].mean()
            _, p = nw_mean_p(dn.to_numpy(), lag=5)
            rows.append(
                dict(
                    win=f"{5 * nor}m",
                    label=label,
                    name=name,
                    n=len(a),
                    days=len(dn),
                    ex=float(a["ex"].mean()),
                    net=float(a["net"].mean()),
                    p=p,
                    day=dn,
                )
            )
    q = bh_q(np.array([r["p"] for r in rows]))
    for r, qq in zip(rows, q, strict=True):
        r["q"], r["lead"] = float(qq), bool(qq < 0.05 and r["net"] > 0)
    return rows


def selftest() -> None:
    rng = np.random.default_rng(5)
    D = 120
    C = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, (D, 75)), axis=1))
    O = np.c_[C[:, :1], C[:, :-1]]
    H, L, V = np.maximum(O, C) * 1.001, np.minimum(O, C) * 0.999, rng.lognormal(8, 0.3, (D, 75))
    full = events(O, H, L, C, V, 3)
    k = 40  # no look-ahead: scramble every bar after slot k of day 60; breaks signalled at or before k must not change
    O2, H2, L2, C2, V2 = (x.copy() for x in (O, H, L, C, V))
    for x in (O2, H2, L2, C2, V2):
        x[60, k + 1 :] = rng.normal(100, 5, 75 - k - 1)
    cut = events(O2, H2, L2, C2, V2, 3)
    for key in ("up", "dn"):
        a, b = full[key], cut[key]
        ia, ib = (a["d"] == 60) & (a["s"] <= k), (b["d"] == 60) & (b["s"] <= k)
        assert ia.sum() == ib.sum() and (a["s"][ia] == b["s"][ib]).all()
        e = a  # the first break really is a close beyond the range, with none earlier
        for d, s in zip(e["d"][:30], e["s"][:30], strict=True):
            lvl, sl = (H[d, :3].max(), np.greater) if key == "up" else (L[d, :3].min(), np.less)
            assert sl(C[d, s], lvl) and not sl(C[d, 3:s], lvl).any()
    assert len(full["up"]["d"]) > 10 and len(full["dn"]["d"]) > 10
    f = np.full(
        (D, 75), 100.0
    )  # flat world: a close never leaves the range, so no trades; nudge one bar to force some
    f2 = f.copy()
    f2[:, 10] = 101.0
    rows = run([(f2, f2, f2, f2, f2 + 1)], D, [np.arange(D)])
    assert rows and all(abs(r["ex"]) < 1e-9 for r in rows), (
        "single stock = its own benchmark only when flat after entry"
    )
    print("selftest ok: breaks causal, first-break definition, benchmark nets out")


def main() -> None:
    files = sorted(CACHE.glob("*.npz"), key=lambda p: int(p.stem))
    stocks, days = [], []
    for p in files:
        O, H, L, C, V, d = prepare(np.load(p))
        stocks.append((O, H, L, C, V))
        days.append(d)
    cal = np.unique(np.concatenate(days))
    cal_idx = [np.searchsorted(cal, d) for d in days]
    print(
        f"{len(stocks)} liquid stocks, {len(cal)} sessions {cal[0]}..{cal[-1]}; order Rs {ORDER:,.0f}; intraday charges {100 * intraday_charges(ORDER):.3f}% + slippage"
    )
    rows = run(stocks, len(cal), cal_idx)
    print(
        f"{'win':>4s} {'side':>5s} {'variant':16s} {'events':>8s} {'days':>5s} {'excess%':>8s} {'net%':>7s} {'p':>7s} {'BH q':>7s} {'yrs+':>5s}  verdict"
    )
    for r in rows:
        yr = r["day"].groupby(pd.DatetimeIndex(cal[r["day"].index.to_numpy()]).year).mean()
        print(
            f"{r['win']:>4s} {r['label']:>5s} {r['name']:16s} {r['n']:8d} {r['days']:5d} {100 * r['ex']:8.3f} {100 * r['net']:7.3f} {r['p']:7.4f} {r['q']:7.4f} {int((yr > 0).sum())}/{len(yr)}  {'LEAD' if r['lead'] else 'no'}"
        )
    print(f"\n{sum(r['lead'] for r in rows)} LEAD of {len(rows)} tests (BH across all).")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    selftest() if ap.parse_args().selftest else main()
