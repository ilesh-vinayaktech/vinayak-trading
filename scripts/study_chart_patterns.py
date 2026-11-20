# ruff: noqa: E501, B023, E741
"""Classic chart-pattern study (2026-11-20). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN; nothing below was tuned.

Question: do flag, cup-and-handle, triangle, double-bottom/top breakouts beat the market after real costs?
Pivots: a pivot high/low is the extreme of +-5 bars; it is only KNOWN 5 bars later (no look-ahead; `--selftest` checks this).
Signal bar n = the bar whose CLOSE breaks the pattern line. Entry = OPEN of n+1. Exit = CLOSE of session n+H, H in (10, 20). Cooldown: one signal per stock per pattern per 20 sessions.
BULLISH (traded):
  double_bottom  2 pivot lows 15..60 bars apart, within 3% of each other, neckline (highest high between) >= 8% above them, price fell >=10% from its 60-bar high before the first low;
                 close breaks above the neckline <= 30 bars after the 2nd low.
  cup_handle     left rim and right rim (pivot highs 30..120 bars apart, within 5%), cup depth 12..35%, cup low in the middle half; handle after the right rim: 3..12% pullback, low stays in the
                 upper half of the cup, 5..30 bars; close breaks above the rim.
  bull_flag      pole = 15 bars rising >= 20% (low before high); flag = 5..15 bars, tight (range <= 12% of pole top), retraces <= 50% of the pole, high <= 1.03 x pole top; close breaks above the flag high.
  asc_triangle   flat top (2 pivot highs 8+ bars apart within 1.5%), rising lows (2 pivot lows, 2%+ higher), span 15..80 bars; close breaks above the top.
  sym_triangle_up  falling highs + rising lows (2 pivots each, 1% steps, 5+ bars apart), span 20..80 bars, width now <= 60% of start width; close breaks above the upper line.
BEARISH (descriptive only, the product is long-only): double_top, sym_triangle_dn (close breaks below the lower line).
Universe: liquid (20-day mean turnover >= Rs 5 crore), EQ, outside +-25/+22 sessions of a price-changing corporate action. Kite adjusted bars (study_common.BARS). Dev data only: 2019-11..2024-12 (holdout 2025+ NOT read).
Excess = trade return minus the equal-weight liquid-stock market return over the same open->close window. Net = minus the DB-schedule round trip (study_common.vec_round_trip).
Control = the same excess for EVERY liquid stock-day (a random entry), so pattern edge can be read against "a random stock".
SUCCESS RULE (fixed now), per bullish pattern and horizon (10 tests, so 99.5% CI): net excess per signal date (mean of per-date means) has CI above 0 AND is positive in >=4 of the 5 years 2020-24 AND >=300 trades. <300 trades = INCONCLUSIVE. Else FAIL.
usage: study_chart_patterns.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np

K, COOL, HORIZONS = 5, 20, (10, 20)
BULL = ("double_bottom", "cup_handle", "bull_flag", "asc_triangle", "sym_triangle_up")
BEAR = ("double_top", "sym_triangle_dn")


def pivots(x: np.ndarray, high: bool) -> np.ndarray:
    """Indexes i where x[i] is the extreme of x[i-K..i+K] (first one on ties). Known only at i+K."""
    out = []
    for i in range(K, len(x) - K):
        w = x[i - K : i + K + 1]
        if x[i] == (w.max() if high else w.min()) and (w == x[i]).argmax() == K:
            out.append(i)
    return np.array(out, dtype=int)


def detect(cc: np.ndarray, hh: np.ndarray, ll: np.ndarray) -> dict[str, list[int]]:
    """Signal bars per pattern. Uses only bars <= n at bar n (pivots are taken only once confirmed K bars later)."""
    ph, pl = pivots(hh, True), pivots(ll, False)
    sig: dict[str, list[int]] = {p: [] for p in BULL + BEAR}
    busy = dict.fromkeys(sig, -1)
    for n in range(130, len(cc) - 1):
        up, dn = cc[n] > cc[n - 1], cc[n] < cc[n - 1]
        if not (up or dn):
            continue
        H = ph[: np.searchsorted(ph, n - K, side="right")]
        L = pl[: np.searchsorted(pl, n - K, side="right")]
        hit: list[str] = []
        if up and len(L) >= 2:  # double bottom
            l1, l2 = L[-2], L[-1]
            neck = hh[l1 : l2 + 1].max()
            if (
                15 <= l2 - l1 <= 60
                and abs(ll[l2] / ll[l1] - 1) <= 0.03
                and neck >= 1.08 * max(ll[l1], ll[l2])
                and ll[l1] <= 0.9 * hh[max(0, l1 - 60) : l1 + 1].max()
                and cc[n] > neck
                and n - l2 <= 30
                and cc[l2 + 1 : n].max() <= neck
            ):
                hit.append("double_bottom")
        if dn and len(H) >= 2:  # double top
            h1, h2 = H[-2], H[-1]
            val = ll[h1 : h2 + 1].min()
            if (
                15 <= h2 - h1 <= 60
                and abs(hh[h2] / hh[h1] - 1) <= 0.03
                and val <= 0.92 * min(hh[h1], hh[h2])
                and hh[h1] >= 1.1 * ll[max(0, h1 - 60) : h1 + 1].min()
                and cc[n] < val
                and n - h2 <= 30
                and cc[h2 + 1 : n].min() >= val
            ):
                hit.append("double_top")
        if up and len(H) >= 2:  # cup and handle: right rim among the last 3 pivot highs
            for bi in range(1, min(3, len(H)) + 1):
                b = H[-bi]
                if not 5 <= n - b <= 30:
                    continue
                cand = [
                    a
                    for a in H[: len(H) - bi]
                    if 30 <= b - a <= 120 and abs(hh[b] / hh[a] - 1) <= 0.05
                ]
                if not cand:
                    continue
                a = cand[-1]
                m = a + int(np.argmin(ll[a : b + 1]))
                rim = max(hh[a], hh[b])
                depth = 1 - ll[m] / min(hh[a], hh[b])
                hl = ll[b + 1 : n].min()
                if (
                    0.12 <= depth <= 0.35
                    and a + 0.25 * (b - a) <= m <= a + 0.75 * (b - a)
                    and 0.88 * hh[b] <= hl <= 0.97 * hh[b]
                    and hl >= ll[m] + 0.5 * (rim - ll[m])
                    and cc[n] > rim
                    and cc[b + 1 : n].max() <= rim
                ):
                    hit.append("cup_handle")
                    break
        if up:  # bull flag
            for f in range(5, 16):
                w0 = n - f
                if w0 < 17:
                    continue
                pole_l, pole_h = ll[w0 - 15 : w0].min(), hh[w0 - 15 : w0].max()
                if (
                    ll[w0 - 15 : w0].argmin() < hh[w0 - 15 : w0].argmax()
                    and pole_h / pole_l >= 1.2
                    and hh[w0:n].max() <= 1.03 * pole_h
                    and (hh[w0:n].max() - ll[w0:n].min()) <= 0.12 * pole_h
                    and ll[w0:n].min() >= pole_h - 0.5 * (pole_h - pole_l)
                    and cc[n] > hh[w0:n].max()
                ):
                    hit.append("bull_flag")
                    break
        if len(H) >= 2 and len(L) >= 2:  # triangles
            h1, h2, l1, l2 = H[-2], H[-1], L[-2], L[-1]
            if (
                up
                and abs(hh[h2] / hh[h1] - 1) <= 0.015
                and h2 - h1 >= 8
                and ll[l2] >= 1.02 * ll[l1]
                and 15 <= n - min(h1, l1) <= 80
                and n - max(h2, l2) <= 40
            ):
                top = max(hh[h1], hh[h2])
                if cc[n] > top and cc[n - 1] <= top:
                    hit.append("asc_triangle")
            if (
                h2 - h1 >= 5
                and l2 - l1 >= 5
                and hh[h2] < 0.99 * hh[h1]
                and ll[l2] > 1.01 * ll[l1]
                and 20 <= n - min(h1, l1) <= 80
                and n - max(h2, l2) <= 40
            ):
                su, sl = (hh[h2] - hh[h1]) / (h2 - h1), (ll[l2] - ll[l1]) / (l2 - l1)
                x0 = min(h1, l1)
                upper = lambda x: hh[h1] + su * (x - h1)  # noqa: E731
                lower = lambda x: ll[l1] + sl * (x - l1)  # noqa: E731
                w0, w1 = upper(x0) - lower(x0), upper(n - 1) - lower(n - 1)
                if 0 < w1 <= 0.6 * w0:
                    if up and cc[n] > upper(n) and cc[n - 1] <= upper(n - 1):
                        hit.append("sym_triangle_up")
                    if dn and cc[n] < lower(n) and cc[n - 1] >= lower(n - 1):
                        hit.append("sym_triangle_dn")
        for p in hit:
            if n >= busy[p]:
                sig[p].append(n)
                busy[p] = n + COOL
    return sig


def selftest() -> None:
    # 1) a clean W with a neckline break fires double_bottom
    base = np.r_[
        np.full(130, 100.0),
        np.linspace(100, 80, 15),
        np.linspace(80, 92, 12),
        np.linspace(92, 80.5, 12),
        np.linspace(80.5, 96, 15),
        [97, 98, 99],
    ]
    hh, ll = base * 1.002, base * 0.998
    s = detect(base, hh, ll)
    assert s["double_bottom"], "clean W not detected"
    # 2) no look-ahead: every signal is reproduced when all later bars are removed
    rng = np.random.default_rng(1)
    cc = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 2500)))
    hh, ll = (
        cc * (1 + np.abs(rng.normal(0, 0.01, cc.size))),
        cc * (1 - np.abs(rng.normal(0, 0.01, cc.size))),
    )
    full, n_sig = detect(cc, hh, ll), 0
    for p, ns in full.items():
        for n in ns[:15]:
            cut = detect(cc[: n + 2], hh[: n + 2], ll[: n + 2])
            assert n in cut[p], f"look-ahead: {p} signal at {n} changes when future bars are cut"
            n_sig += 1
    assert n_sig > 20, f"random walk gave only {n_sig} signals to check"
    print(
        f"selftest ok: W detected, {n_sig} random-walk signals reproduce without future bars; counts { {p: len(v) for p, v in full.items()} }"
    )


def main(db: str) -> None:
    import pandas as pd
    import psycopg
    from study_common import BARS, Costs, describe, vec_round_trip

    from algo.research import next_session_features as ns

    END, FIRST = "2025-01-01", np.datetime64("2019-11-01")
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
    )  # noqa: E741
    idx, cols = C.index.values, list(C.columns)
    T, S = C.shape
    o, h, low, c, v = (x.to_numpy(dtype=float) for x in (O, H, L, C, V))
    _, bad = ns.corporate_action_masks(idx, cols, acts)
    liquid = ((C * V).rolling(20, min_periods=15).mean() / 1e7).to_numpy() >= 5.0
    liquid &= ~bad & np.isfinite(c)
    print(f"panel {T} sessions x {S} stocks; {describe(costs)}")

    moc = np.where(liquid, c / o - 1, np.nan)
    mcc = np.full((T, S), np.nan)
    mcc[1:] = c[1:] / c[:-1] - 1
    mcc = np.where(liquid & np.isfinite(mcc), mcc, np.nan)
    with np.errstate(all="ignore"):
        m_oc, m_cc = np.nan_to_num(np.nanmean(moc, axis=1)), np.nan_to_num(np.nanmean(mcc, axis=1))
    cum = np.cumsum(np.log1p(m_cc))
    mkt = lambda e, x: np.expm1(np.log1p(m_oc[e]) + cum[x] - cum[e])  # noqa: E731  open[e] -> close[x]

    years = pd.DatetimeIndex(idx).year.values
    z = NormalDist().inv_cdf(1 - 0.005 / 2)  # 10 bullish tests
    trades: list[tuple] = []  # pattern, H, date_i, year, ex, net
    for j in range(S):
        fin = np.nonzero(
            np.isfinite(c[:, j])
            & np.isfinite(h[:, j])
            & np.isfinite(low[:, j])
            & np.isfinite(o[:, j])
        )[0]
        if len(fin) < 260:
            continue
        sig = detect(c[fin, j], h[fin, j], low[fin, j])
        for pat, ns_ in sig.items():
            for n in ns_:
                i = fin[n]
                if idx[i] < FIRST or not liquid[i, j] or fin[n + 1] - i > 3:
                    continue
                for hz in HORIZONS:
                    if n + hz >= len(fin):
                        continue
                    e, x = fin[n + 1], fin[n + hz]
                    ex = c[x, j] / o[e, j] - 1 - mkt(e, x)
                    rt = vec_round_trip(
                        costs,
                        idx[[e]],
                        idx[[x]],
                        np.array([o[e, j] * v[e, j]]),
                        np.array([c[x, j] * v[x, j]]),
                    )[0]
                    trades.append((pat, hz, i, int(years[i]), ex, ex - rt))
    df = pd.DataFrame(trades, columns=["pat", "hz", "i", "year", "ex", "net"])

    def stats(g: "pd.DataFrame", col: str) -> tuple[float, float, float, int, int]:
        per = g.groupby("i")[col].mean()
        m, se = per.mean(), per.std(ddof=1) / np.sqrt(len(per))
        yrs = int((g.groupby("year")[col].mean().reindex(range(2020, 2025)) > 0).sum())
        return m, m - z * se, m + z * se, yrs, len(g)

    print("\nCONTROL: every liquid stock-day as a random entry (gross excess vs market, %):")
    for hz in HORIZONS:
        e_, x_ = np.arange(1, T - hz), np.arange(hz, T - 1)
        with np.errstate(all="ignore"):
            ex = c[x_] / o[e_] - 1 - mkt(e_, x_)[:, None]
        ok = liquid[e_ - 1] & np.isfinite(ex) & (idx[e_ - 1] >= FIRST)[:, None]
        print(
            f"  H={hz}: mean {100 * ex[ok].mean():+.3f}%  median {100 * np.median(ex[ok]):+.3f}%  (n={ok.sum():,})"
        )

    print(f"\n{'pattern':16s} H  trades   gross%   net%   [99.5% CI net]   yrs>0   verdict")
    for pat in BULL + BEAR:
        for hz in HORIZONS:
            g = df[(df.pat == pat) & (df.hz == hz)]
            if g.empty:
                print(f"{pat:16s} {hz:2d}     0")
                continue
            m, lo, hi, yrs, n = stats(g, "net")
            gm = g.ex.mean()
            if pat in BEAR:
                v_ = "descriptive (stock minus market; negative = fell more)"
            else:
                v_ = "INCONCLUSIVE" if n < 300 else ("PASS" if lo > 0 and yrs >= 4 else "FAIL")
            print(
                f"{pat:16s} {hz:2d} {n:7d} {100 * gm:+7.2f} {100 * m:+7.2f}  [{100 * lo:+.2f},{100 * hi:+.2f}]  {yrs}/5   {v_}"
            )
    print("\nper-year net% (bullish, H=20):")
    for pat in BULL:
        g = df[(df.pat == pat) & (df.hz == 20)]
        print(
            f"  {pat:16s}",
            {
                y: round(100 * g[g.year == y].net.mean(), 2) if (g.year == y).any() else None
                for y in range(2020, 2025)
            },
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
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        main(a.db)
