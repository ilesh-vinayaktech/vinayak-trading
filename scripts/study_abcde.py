# ruff: noqa: E501, B023, E741
"""ABCDE pattern study (2026-11-21, owner: "there is an ABCDE pattern, have we tried it?"; the owner chose the rising five-pivot trend version). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN; nothing below was tuned.

Pivots: as study_chart_patterns.py: a pivot high/low is the extreme of +-5 bars and is only KNOWN 5 bars later (`--selftest` checks that no signal changes when later bars are cut).
ABCDE (bullish, five alternating confirmed pivots A low, B high, C low, D high, E low, zigzag-cleaned: of two same-type pivots in a row the more extreme is kept):
  rising structure: B >= 1.08 x A (a real first leg); C >= 1.01 x A and E >= 1.01 x C (higher lows); D >= 1.01 x B (a higher high);
  pullbacks of ordinary depth: C retraces 20-70% of the A->B leg, E retraces 20-70% of the C->D leg; A..E spans at most 150 bars.
  SIGNAL bar n: the close breaks above D's high, no earlier close since E did, and n is at most 40 bars after E. Cooldown 20 bars per stock.
Entry = OPEN of n+1. Exit = CLOSE of session n+H, H in (10, 20, 40). Universe, costs, market adjustment, dev-only window (2019-11..2024-12; the holdout is NOT read): exactly as study_chart_patterns.py.
CONTROLS: (1) every liquid stock-day as a random entry; (2) a PLAIN 20-day-high breakout with no pattern (first close above the highest close of the previous 20 sessions), the earlier chart-pattern study found it the same or better than any pattern.
SUCCESS RULE (fixed now): for abcde at each horizon (3 tests, 98.3% CI): net excess per signal date has CI above 0 AND is positive in >= 4 of the 5 years 2020-24 AND >= 300 trades AND beats the plain-breakout control's net mean at that horizon. Otherwise FAIL (or INCONCLUSIVE under 300 trades).
usage: study_abcde.py [--db URL] | --selftest"""

import argparse
import os
import sys
from pathlib import Path
from statistics import NormalDist

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_chart_patterns import COOL, K, pivots  # noqa: E402

HORIZONS = (10, 20, 40)
PATTERNS = ("abcde", "break20")


def zigzag(
    ph: np.ndarray, pl: np.ndarray, hh: np.ndarray, ll: np.ndarray, n: int
) -> list[tuple[int, str]]:
    """The alternating confirmed pivots as of bar n, same-type neighbours collapsed to the more extreme."""
    H = ph[: np.searchsorted(ph, n - K, side="right")][-14:]
    L = pl[: np.searchsorted(pl, n - K, side="right")][-14:]
    out: list[tuple[int, str]] = []
    for i, t in sorted([(int(i), "H") for i in H] + [(int(i), "L") for i in L]):
        if out and out[-1][1] == t:
            j = out[-1][0]
            if (t == "H" and hh[i] > hh[j]) or (t == "L" and ll[i] < ll[j]):
                out[-1] = (i, t)
        else:
            out.append((i, t))
    return out


def detect(cc: np.ndarray, hh: np.ndarray, ll: np.ndarray) -> dict[str, list[int]]:
    """Signal bars per pattern. Uses only bars <= n at bar n."""
    ph, pl = pivots(hh, True), pivots(ll, False)
    sig: dict[str, list[int]] = {p: [] for p in PATTERNS}
    busy = dict.fromkeys(sig, -1)
    for n in range(130, len(cc) - 1):
        hit: list[str] = []
        if cc[n] > cc[n - 20 : n].max() and cc[n - 1] <= cc[n - 21 : n - 1].max():
            hit.append("break20")
        z = zigzag(ph, pl, hh, ll, n)
        if len(z) >= 5 and [t for _, t in z[-5:]] == list("LHLHL"):
            (a, _), (b, _), (c_, _), (d, _), (e, _) = z[-5:]
            A, B, C, D, E = ll[a], hh[b], ll[c_], hh[d], ll[e]
            if (
                B >= 1.08 * A and C >= 1.01 * A and E >= 1.01 * C and D >= 1.01 * B
                and 0.2 <= (B - C) / (B - A) <= 0.7 and 0.2 <= (D - E) / (D - C) <= 0.7
                and e - a <= 150 and n - e <= 40
                and cc[n] > D and cc[e + 1 : n].max() <= D
            ):  # fmt: skip
                hit.append("abcde")
        for p in hit:
            if n >= busy[p]:
                sig[p].append(n)
                busy[p] = n + COOL
    return sig


def selftest() -> None:
    # 1) a clean rising five-pivot trend with a break above D fires abcde
    base = np.r_[
        np.full(130, 100.0),
        np.linspace(100, 90, 8),  # down to A = 90
        np.linspace(90, 110, 14),  # up to B = 110
        np.linspace(110, 98, 10),  # C = 98: retraces 60% of A->B, higher than A
        np.linspace(98, 118, 14),  # D = 118 > B
        np.linspace(118, 106, 10),  # E = 106: retraces 60% of C->D, higher than C
        np.linspace(106, 117, 14),
        np.array([118.5, 120, 122]),
    ]
    hh, ll = base * 1.002, base * 0.998
    s = detect(base, hh, ll)
    assert s["abcde"], "clean ABCDE not detected"
    # 2) no look-ahead: every signal is reproduced when all later bars are removed
    rng = np.random.default_rng(3)
    cc = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 9000)))
    hh, ll = (
        cc * (1 + np.abs(rng.normal(0, 0.01, cc.size))),
        cc * (1 - np.abs(rng.normal(0, 0.01, cc.size))),
    )
    full, n_sig = detect(cc, hh, ll), 0
    for p, ns in full.items():
        for n in ns[:12]:
            cut = detect(cc[: n + 2], hh[: n + 2], ll[: n + 2])
            assert n in cut[p], f"look-ahead: {p} signal at {n} changes when future bars are cut"
            n_sig += 1
    assert len(full["abcde"]) >= 3, (
        f"random walk gave only {len(full['abcde'])} abcde signals to check"
    )
    print(
        f"selftest ok: clean ABCDE detected, {n_sig} random-walk signals reproduce without future bars; counts { {p: len(v) for p, v in full.items()} }"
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
    z = NormalDist().inv_cdf(1 - 0.05 / 3 / 2)  # 3 horizons of the one pattern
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

    print(f"\n{'pattern':10s} H  trades   gross%   net%   [98.3% CI net]   yrs>0   verdict")
    ctl = {}
    for pat in PATTERNS:
        for hz in HORIZONS:
            g = df[(df.pat == pat) & (df.hz == hz)]
            if g.empty:
                print(f"{pat:10s} {hz:2d}     0")
                continue
            mm, lo, hi, yrs, n = stats(g, "net")
            if pat == "break20":
                ctl[hz] = mm
                v_ = "control (plain 20-day-high breakout, no pattern)"
            else:
                v_ = (
                    "INCONCLUSIVE"
                    if n < 300
                    else ("PASS" if lo > 0 and yrs >= 4 and mm > ctl.get(hz, -9) else "FAIL")
                )
            print(
                f"{pat:10s} {hz:2d} {n:7d} {100 * g.ex.mean():+7.2f} {100 * mm:+7.2f}  [{100 * lo:+.2f},{100 * hi:+.2f}]  {yrs}/5   {v_}"
            )
    print("\nper-year net% (H=20):")
    for pat in PATTERNS:
        g = df[(df.pat == pat) & (df.hz == 20)]
        print(
            f"  {pat:10s}",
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
        main(a.db)
