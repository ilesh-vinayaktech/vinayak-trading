# ruff: noqa: E501, E741
"""roan-maverick/tradingview-mathematical-indicator (docs/SPECIFICATION.md, MIT) tested on our 5-minute NSE bars 2019-2024, net of the owner's intraday costs. 2025-26 (holdout) is NOT read.

Rules as in the spec, adapted to NSE (nothing tuned; every number is the spec's default):
 * Session = the first hour, 09:15-10:15 IST (the spec's own "first hour of the session" rule); breakout candle must close inside it; range may only use bars of the same day (no pre-open bars on NSE).
 * Story = yesterday's daily candle + "the last 4H candle before the session". NSE has no such candle: we use the previous day's last 4 hours (11:30-15:30). Both agree -> that side only. Mixed -> daily ceiling/floor (0.25 daily ATR), then weekly staircase (pivot strength 2, daily staircase if weekly missing), then daily candle, then the 4H candle.
 * Levels (ceilings/floors on candle bodies, broken only by a close of their own timeframe, newest 3 per side): daily (n=1), 1H (n=2), 15m (n=2). The spec's 4H level timeframe and the 0.15 ATR merge of nearby levels are skipped.
 * Clean zones on 15m (>=3 candles one way, one opposite candle = pause, two = end, move >= 1.5 ATR(14)); a zone becomes usable when its move has ended (the spec updates it live); it dies when a 1H/15m level forms inside it (8% padding); newest 8. Entry candle's high (low for shorts) must be inside an active zone.
 * Pre-session 4H candle "ran" (body >= 60% of range and range >= 1 ATR) in the bias direction -> range must reach the 38.2% pullback.
 * Range: 3-20 candles, >=2 opposite candles, height 0.5-4 ATR(14, 5m); breakout candle with body >= 50% of its range, size <= 50% of the range height; BUY STOP at its high (SELL STOP at its low), stop loss at its other end, cancelled after 6 candles, rubber-band wick rule (wick >= 0.10 ATR and >= 20% of the candle) with a dip-first assumption on the same candle.
 * Management: 50% off at 1R and stop to entry; rest to the first unbroken level beyond 1R, capped at 3R; pre-level touched before 1R -> stop to entry; "too fast" exit (3 straight candles once up >= 1.5R); time stop 240 min; flat by 15:15. One trade at a time, max 2 per day. The liquidity-grab label is cosmetic in the spec and skipped.
 * Costs: Rs 20,000 per trade, the owner's intraday charges + the same slippage model as scripts/intraday_lib.py (one round trip).

PRE-REGISTERED PASS BAR (written before the first run, same as study_intraday_json.py): net per trade > 0 with the 95% day-block bootstrap CI above zero, AND net > 0 in at least 4 of the 6 years, AND at least 2,000 trades, AND net above a matched control (same stock, day, side and entry bar, bought/sold at that bar's open and held to the same exit bar, no stops or targets), so drift does not count.
One run per variant; every variant is a NEW trial (2026-11-22: trial 1 = 4H story candle, trials 2-3 = --story-min 15 and 30, owner's request). usage: study_roan_indicator.py [--n 0] [--workers 3]"""

import argparse
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from intraday_lib import intraday_charges, prepare
from study_intraday_json import boot

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "intraday5m"
ORDER = 20_000.0
CH = intraday_charges(ORDER)
NB, TX, WIN_END, YEARS = 75, 71, 11, range(2019, 2025)
INF = float("inf")


def wil(x: np.ndarray, n: int = 14) -> np.ndarray:
    return pd.Series(x).ewm(alpha=1 / n, adjust=False, min_periods=n).mean().to_numpy()


def tr(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> np.ndarray:
    pc = np.concatenate([[np.nan], c[:-1]])
    return np.fmax(h - l, np.fmax(abs(h - pc), abs(l - pc)))


def wsum(x: np.ndarray, n: int) -> np.ndarray:
    cs = np.concatenate([[0.0], np.cumsum(x)])
    out = np.full(len(x), np.nan)
    out[n - 1 :] = cs[n:] - cs[:-n]
    return out


class Levels:
    """Ceilings (+1) and floors (-1) on candle bodies of one timeframe. avail/brk are 5-minute global indices (day*75+slot) at which the level is confirmed / broken by a close."""

    def __init__(
        self,
        o: np.ndarray,
        c: np.ndarray,
        n: int,
        gend: np.ndarray,
        window: int = 3000,
        atr: np.ndarray | None = None,
    ):
        g, r = (c > o).astype(float), (c < o).astype(float)
        gs, rs = wsum(g, n), wsum(r, n)
        og, orr = np.full(len(o), np.nan), np.full(len(o), np.nan)
        og[n:], orr[n:] = gs[:-n], rs[:-n]
        ceil, floor = (og == n) & (rs == n), (orr == n) & (gs == n)
        bt, bb = np.maximum(o, c), np.minimum(o, c)
        mx = pd.Series(bt).rolling(2 * n).max().to_numpy()
        mn = pd.Series(bb).rolling(2 * n).min().to_numpy()
        idx = np.flatnonzero(ceil | floor)
        self.kind = np.where(ceil[idx], 1, -1)
        self.price = np.where(ceil[idx], mx[idx], mn[idx])
        self.avail = gend[idx]
        brk = np.full(len(idx), INF)
        for q, (t, p, k) in enumerate(zip(idx, self.price, self.kind, strict=True)):
            seg = c[t + 1 : t + 1 + window]
            hit = np.flatnonzero(seg > p if k == 1 else seg < p)
            if hit.size:
                brk[q] = gend[t + 1 + hit[0]]
        self.brk = brk
        if (
            atr is not None
        ):  # spec: a new level within 0.15 ATR of an unbroken same-side level of its timeframe only adds a touch to it
            keep: list[int] = []
            for q in range(len(idx)):
                a_ = atr[idx[q]]
                if np.isfinite(a_) and any(
                    self.kind[r] == self.kind[q]
                    and self.brk[r] > self.avail[q]
                    and abs(self.price[r] - self.price[q]) <= 0.15 * a_
                    for r in keep[-60:]
                ):
                    continue
                keep.append(q)
            k_ = np.array(keep, dtype=int)
            self.kind, self.price, self.avail, self.brk = (
                self.kind[k_],
                self.price[k_],
                self.avail[k_],
                self.brk[k_],
            )

    def unbroken(self, g: float, k: int = 3) -> tuple[list[float], list[float]]:
        """(ceiling prices, floor prices): the newest k unbroken of each at 5-minute index g."""
        i = int(np.searchsorted(self.avail, g, "right"))
        cs: list[float] = []
        fs: list[float] = []
        for t in range(i - 1, max(i - 600, -1), -1):
            if self.brk[t] > g:
                side = cs if self.kind[t] == 1 else fs
                if len(side) < k:
                    side.append(float(self.price[t]))
                if len(cs) >= k and len(fs) >= k:
                    break
        return cs, fs


def stair(h: np.ndarray, l: np.ndarray, n: int = 2) -> np.ndarray:
    """+1 up / -1 down / 0 box / nan unknown, using only pivots confirmed (n bars later) by bar t."""
    N = len(h)
    st = np.full(N, np.nan)
    hs: list[float] = []
    ls: list[float] = []
    for t in range(N):
        p = t - n
        if p >= n:
            if h[p] > h[p - n : p].max() and h[p] > h[p + 1 : p + n + 1].max():
                hs.append(h[p])
            if l[p] < l[p - n : p].min() and l[p] < l[p + 1 : p + n + 1].min():
                ls.append(l[p])
        if len(hs) >= 2 and len(ls) >= 2:
            st[t] = (
                1
                if hs[-1] > hs[-2] and ls[-1] > ls[-2]
                else -1
                if hs[-1] < hs[-2] and ls[-1] < ls[-2]
                else 0
            )
    return st


def clean_zones(
    o: np.ndarray, c: np.ndarray, atr: np.ndarray, gend: np.ndarray, live: bool = False
) -> list[list[tuple[float, float, float]]]:
    """15m clean zones, each a list of versions (avail_g, lo, hi): >=3 same-direction candles, one opposite = pause, two in a row = end; move >= 1.5 ATR.
    live=False: one version when the move has ended. live=True (the spec): the zone appears as soon as the rule is met and widens while the move continues."""
    zones: list[list[tuple[float, float, float]]] = []
    d = np.sign(c - o)
    run, cnt, first, ext, opp = 0, 0, 0.0, 0.0, 0
    cur: list[tuple[float, float, float]] | None = None
    for t in range(len(o)):
        if run == 0:
            if d[t] != 0:
                run, cnt, first, ext, opp, cur = d[t], 1, o[t], c[t], 0, None
            continue
        if d[t] == run:
            cnt, ext, opp = cnt + 1, c[t], 0
            if live and cnt >= 3 and np.isfinite(atr[t]) and abs(ext - first) >= 1.5 * atr[t]:
                ver = (float(gend[t]), min(first, ext), max(first, ext))
                if cur is None:
                    cur = [ver]
                    zones.append(cur)
                else:
                    cur.append(ver)
            continue
        opp += 1
        if opp < 2:
            continue
        # two opposite candles in a row: the move ended
        if not live and cnt >= 3 and np.isfinite(atr[t]) and abs(ext - first) >= 1.5 * atr[t]:
            zones.append([(float(gend[t]), min(first, ext), max(first, ext))])
        run, cnt, first, ext, opp, cur = d[t], 2, o[t - 1], c[t], 0, None
    return zones


def stock_trades(
    z: dict, upto: int | None = None, story_n: int = 0, full: bool = False, rb_alt: bool = False
) -> pd.DataFrame:
    """full: the spec's remaining pieces (4H levels, level merging, live clean zones, daily-ceiling block latched for the day; the story candle is then NSE's real last 4H candle 13:15-15:30). rb_alt: if/elif reading of the rubber-band rules.
    story_n = 0: the 'last 4H candle' is the previous day's 11:30-15:30. story_n = 3 / 6: it is the previous day's last 15m / 30m candle (end-aligned blocks of story_n bars; ATR on that same candle series)."""
    O, H, L, C, V, days = prepare(z)
    if upto:
        O, H, L, C, V, days = O[:upto], H[:upto], L[:upto], C[:upto], V[:upto], days[:upto]
    D = len(days)
    if D < 60:
        return pd.DataFrame()
    A5 = wil(tr(H.ravel(), L.ravel(), C.ravel())).reshape(D, NB)
    tv = np.cumsum(C * V, 1)
    # daily, previous-4-hours candle, ATRs
    Od, Cd, Hd, Ld = O[:, 0], C[:, -1], H.max(1), L.min(1)
    dATR = wil(tr(Hd, Ld, Cd))
    h4s, l4s = (
        np.stack([H[:, :48].max(1), H[:, 48:].max(1)], 1).ravel(),
        np.stack([L[:, :48].min(1), L[:, 48:].min(1)], 1).ravel(),
    )
    o4s, c4s = np.stack([O[:, 0], O[:, 48]], 1).ravel(), np.stack([C[:, 47], C[:, -1]], 1).ravel()
    atr4s = wil(tr(h4s, l4s, c4s))
    if full:
        o4, c4, h4, l4, ATR4 = (
            O[:, 48],
            C[:, -1],
            H[:, 48:].max(1),
            L[:, 48:].min(1),
            atr4s.reshape(D, 2)[:, 1],
        )
    elif story_n:
        st0 = NB % story_n
        nbk = (NB - st0) // story_n

        def blk(a: np.ndarray) -> np.ndarray:
            return a[:, st0:].reshape(D, nbk, story_n)

        bo, bc, bh, bl = blk(O)[:, :, 0], blk(C)[:, :, -1], blk(H).max(2), blk(L).min(2)
        ATR4 = wil(tr(bh.ravel(), bl.ravel(), bc.ravel())).reshape(D, nbk)[:, -1]
        o4, c4, h4, l4 = bo[:, -1], bc[:, -1], bh[:, -1], bl[:, -1]
    else:
        o4, c4, h4, l4 = O[:, 27], C[:, -1], H[:, 27:].max(1), L[:, 27:].min(1)
        ATR4 = wil(tr(h4, l4, c4))
    # weekly staircase
    iso = pd.DatetimeIndex(days).isocalendar()
    wk = (iso["year"].to_numpy() * 100 + iso["week"].to_numpy()).astype(int)
    wuniq, wi = np.unique(wk, return_inverse=True)
    wH = np.array([Hd[wi == q].max() for q in range(len(wuniq))])
    wL = np.array([Ld[wi == q].min() for q in range(len(wuniq))])
    stW, stD = stair(wH, wL), stair(Hd, Ld)
    # levels
    dl = Levels(Od, Cd, 1, np.arange(D) * NB + NB - 1, atr=dATR if full else None)
    O15, C15, H15, L15 = (a[:, :75].reshape(D, 25, 3) for a in (O, C, H, L))
    o15, c15 = O15[:, :, 0].ravel(), C15[:, :, 2].ravel()
    h15, l15 = H15.max(2).ravel(), L15.min(2).ravel()
    g15 = (np.arange(D)[:, None] * NB + 3 * np.arange(25)[None, :] + 2).ravel()
    O1, C1 = O[:, :72].reshape(D, 6, 12), C[:, :72].reshape(D, 6, 12)
    o1, c1 = O1[:, :, 0].ravel(), C1[:, :, 11].ravel()
    g1 = (np.arange(D)[:, None] * NB + 12 * np.arange(6)[None, :] + 11).ravel()
    atr15 = wil(tr(h15, l15, c15))
    h1, l1 = H[:, :72].reshape(D, 6, 12).max(2).ravel(), L[:, :72].reshape(D, 6, 12).min(2).ravel()
    L15x, L1x = (
        Levels(o15, c15, 2, g15, atr=atr15 if full else None),
        Levels(o1, c1, 2, g1, atr=wil(tr(h1, l1, c1)) if full else None),
    )
    lvls = [dl, L1x, L15x]
    if full:
        g4 = (np.arange(D)[:, None] * NB + np.array([47, NB - 1])[None, :]).ravel()
        L4x = Levels(o4s, c4s, 1, g4, atr=atr4s)
        lvls.append(L4x)
    zl = clean_zones(o15, c15, atr15, g15, live=full)
    pl_av = np.concatenate([lv.avail for lv in lvls[1:]])
    pl_pr = np.concatenate([lv.price for lv in lvls[1:]])
    order_ = np.argsort(pl_av, kind="stable")
    pl_av, pl_pr = pl_av[order_], pl_pr[order_]
    zones = []
    for vers in zl:
        vav = [v[0] for v in vers]
        inval = INF
        for q in range(int(np.searchsorted(pl_av, vav[0], "right")), len(pl_av)):
            _, lo, hi = vers[max(int(np.searchsorted(vav, pl_av[q], "right")) - 1, 0)]
            pad = 0.08 * (hi - lo)
            if lo + pad < pl_pr[q] < hi - pad:
                inval = float(pl_av[q])
                break
        zones.append((vers, vav, inval))
    zav = np.array([q[1][0] for q in zones]) if zones else np.array([])

    def active_zones(g: float) -> list[tuple[float, float]]:
        i = int(np.searchsorted(zav, g, "right"))
        return [
            (q[0][k][1], q[0][k][2])
            for q in zones[max(i - 8, 0) : i]
            if q[2] > g
            for k in (int(np.searchsorted(q[1], g, "right")) - 1,)
        ]

    def all_levels(g: float) -> list[float]:
        out: list[float] = []
        for lv in lvls:
            c_, f_ = lv.unbroken(g)
            out += c_ + f_
        return out

    rows = []
    for d in range(30, D):
        a0 = A5[d]
        if not (np.isfinite(dATR[d - 1]) and np.isfinite(ATR4[d - 1])):
            continue
        g0 = d * NB
        dd, hd = np.sign(Cd[d - 1] - Od[d - 1]), np.sign(c4[d - 1] - o4[d - 1])
        cps, fps = dl.unbroken(g0)
        p0, da = C[d, 0], dATR[d - 1]
        at_c, at_f = any(p0 >= x - 0.25 * da for x in cps), any(p0 <= x + 0.25 * da for x in fps)
        if dd == hd and dd != 0:
            bias = int(dd)
        elif at_c and not at_f:
            bias = -1
        elif at_f and not at_c:
            bias = 1
        else:
            s_ = stW[wi[d] - 1] if wi[d] >= 1 and np.isfinite(stW[wi[d] - 1]) else stD[d - 1]
            bias = int(s_) if s_ in (1, -1) else int(dd or hd)
        if bias == 0:
            continue
        sg = bias
        o2, h2, l2, c2 = (O[d], H[d], L[d], C[d]) if sg == 1 else (-O[d], -L[d], -H[d], -C[d])
        H4, L4 = (h4[d - 1], l4[d - 1]) if sg == 1 else (-l4[d - 1], -h4[d - 1])
        ran = (
            abs(c4[d - 1] - o4[d - 1]) >= 0.6 * (h4[d - 1] - l4[d - 1])
            and (h4[d - 1] - l4[d - 1]) >= ATR4[d - 1]
            and hd == bias
        )
        s, ntr = 3, 0
        while s <= WIN_END and ntr < 2:
            a = a0[s]
            if not np.isfinite(a) or not (c2[s] > o2[s]) or (c2[s] - o2[s]) < 0.5 * (h2[s] - l2[s]):
                s += 1
                continue
            top, bot, opp, best = -INF, INF, 0, None
            for k in range(1, min(20, s) + 1):
                i = s - k
                top, bot, opp = (
                    max(top, o2[i], c2[i]),
                    min(bot, o2[i], c2[i]),
                    opp + (c2[i] < o2[i]),
                )
                if top - bot > 4 * a:
                    break
                if k >= 3 and opp >= 2 and top - bot >= 0.5 * a and c2[s] > top:
                    best = (top, bot)
            if best is None or (h2[s] - l2[s]) > 0.5 * (best[0] - best[1]):
                s += 1
                continue
            lo_c, hi_f = (
                (min(cps) - 0.25 * da if cps else INF),
                (max(fps) + 0.25 * da if fps else -INF),
            )
            blocked = (sg == 1 and (C[d, : s + 1].max() >= lo_c if full else C[d, s] >= lo_c)) or (
                sg == -1 and (C[d, : s + 1].min() <= hi_f if full else C[d, s] <= hi_f)
            )
            if blocked:
                s += 1
                continue
            if ran and best[1] > H4 - 0.382 * (H4 - L4):
                s += 1
                continue
            ext = H[d, s] if sg == 1 else L[d, s]
            if not any(lo <= ext <= hi for lo, hi in active_zones(d * NB + s)):
                s += 1
                continue
            # BUY STOP at h2[s], stop loss at l2[s]
            order, stop, dip, f = h2[s], l2[s], False, None
            for j in range(s + 1, min(s + 7, NB)):
                wick = min(o2[j], c2[j]) - l2[j]
                wok = wick >= 0.10 * a and wick >= 0.20 * (h2[j] - l2[j])
                if h2[j] >= order:
                    if dip or (wok and o2[j] < order):
                        f = j
                    break
                if wok:
                    dip = True
                    if rb_alt:
                        continue
                if c2[j] <= best[0]:
                    break
            if f is None:
                s += 1
                continue
            e = max(o2[f], order)
            risk = e - stop
            r1 = e + risk
            lv = np.array(all_levels(d * NB + f - 1)) * sg
            ahead = lv[lv >= r1]
            tgt = min(float(ahead.min()) if ahead.size else INF, e + 3 * risk)
            pre = lv[(lv > e) & (lv < r1)]
            prelev = float(pre.min()) if pre.size else None
            stp, banked, px, reason, xj = stop, False, None, "time", min(TX, f + 48)
            if c2[f] <= stop:
                px, reason, xj = stop, "stop", f
            else:
                for m in range(f + 1, min(TX, f + 48) + 1):
                    if l2[m] <= stp:
                        px, reason, xj = min(o2[m], stp), "stop", m
                        break
                    if not banked and h2[m] >= r1:
                        banked, stp = True, e
                    elif not banked and prelev is not None and h2[m] >= prelev:
                        stp = e
                    if h2[m] >= tgt:
                        px, reason, xj = tgt, "target", m
                        break
                    if (
                        (c2[m] - e) / risk >= 1.5
                        and m - 2 >= f
                        and all(c2[q] > o2[q] and c2[q] > c2[q - 1] for q in (m, m - 1, m - 2))
                    ):
                        px, reason, xj = c2[m], "toofast", m
                        break
                if px is None:
                    px = c2[xj]
            part = 0.5 if banked else 0.0
            gross = sg * ((1 - part) * (px / e - 1) + part * (r1 / e - 1))
            R = ((1 - part) * (px - e) + part * risk) / risk
            t60 = tv[d, s] - (tv[d, s - 12] if s >= 12 else 0.0)
            slip = min(5 + 500 * ORDER / max(t60, 1.0), 1000) / 1e4
            ctl = sg * (C[d, xj] / O[d, f] - 1)
            rows.append((d, f, sg, gross, CH + 2 * slip, R, reason, xj - f, ctl))
            ntr += 1
            s = xj + 1
    t = pd.DataFrame(
        rows, columns=["day", "slot", "side", "gross", "cost", "R", "reason", "held", "ctl"]
    )
    t["date"] = days[t["day"].to_numpy(dtype=int)]
    return t


def selfcheck(z: dict, story_n: int = 0, full: bool = False, rb_alt: bool = False) -> None:
    """No look-ahead: trades on the first half of a stock's days are identical whether or not the later days exist; no trade enters before the earliest possible bar."""
    D = len(z["days"])
    full_, part = (
        stock_trades(z, None, story_n, full, rb_alt),
        stock_trades(z, D // 2, story_n, full, rb_alt),
    )
    cut = full_[full_["day"] < D // 2 - 1].reset_index(drop=True)
    part = part[part["day"] < D // 2 - 1].reset_index(drop=True)
    cols = ["day", "slot", "side", "gross", "R"]
    pd.testing.assert_frame_equal(cut[cols], part[cols], check_dtype=False)
    assert len(full_) == 0 or (full_["slot"].min() >= 4 and (full_["cost"] > 0).all())


STORY_N, FULL, RB_ALT = 0, False, False


def _init(n: int, full: bool, rb_alt: bool) -> None:
    global STORY_N, FULL, RB_ALT
    STORY_N, FULL, RB_ALT = n, full, rb_alt


def one_stock(iid: int) -> pd.DataFrame:
    t = stock_trades(dict(np.load(CACHE / f"{iid}.npz")), story_n=STORY_N, full=FULL, rb_alt=RB_ALT)
    t["iid"] = iid
    return t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument(
        "--story-min",
        type=int,
        default=0,
        choices=(0, 15, 30),
        help="0 = the spec's 4H candle (previous day 11:30-15:30); 15 / 30 = the previous day's last 15m / 30m candle instead",
    )
    ap.add_argument(
        "--full",
        action="store_true",
        help="spec pieces skipped in trial 1: 4H levels, 0.15 ATR level merging, live clean zones, daily-ceiling block latched for the day, real last-4H candle",
    )
    ap.add_argument(
        "--rb",
        choices=("strict", "alt"),
        default="strict",
        help="rubber-band rules: strict = independent checks in listed order (trial 1); alt = if/elif chain, a dip candle that closes back inside the range keeps the order alive",
    )
    ap.add_argument("--out")
    a = ap.parse_args()
    sn = a.story_min // 5
    a.out = a.out or str(
        ROOT
        / "docs"
        / (
            f"roan-indicator-results{'-' + str(a.story_min) + 'm' if a.story_min else ''}{'-full' if a.full else ''}{'-rbalt' if a.rb == 'alt' else ''}.csv"
        )
    )
    t0 = time.time()
    ids = sorted(int(p.stem) for p in CACHE.glob("*.npz"))
    if a.n:
        ids = ids[: a.n]
    if not ids:
        sys.exit("error: run scripts/intraday_cache.py first")
    for i in ids[:2]:
        selfcheck(dict(np.load(CACHE / f"{i}.npz")), sn, a.full, a.rb == "alt")
    print(
        f"self-check passed (no look-ahead). {len(ids)} stocks, charges {100 * CH:.4f}% + slippage per round trip",
        flush=True,
    )
    parts = []
    with Pool(a.workers, initializer=_init, initargs=(sn, a.full, a.rb == "alt")) as p:
        for k, t in enumerate(p.imap_unordered(one_stock, ids, chunksize=4)):
            parts.append(t)
            if k % 25 == 0:
                print(f"  {k + 1}/{len(ids)} stocks, {time.time() - t0:.0f}s", flush=True)
    T = pd.concat(parts, ignore_index=True)
    T["net"], T["ctl_net"], T["win"] = (
        T["gross"] - T["cost"],
        T["ctl"] - T["cost"],
        (T["gross"] - T["cost"] > 0).astype(int),
    )
    T.to_csv(a.out.replace("results", "trades"), index=False, float_format="%.6f")
    rows = []
    for name, sub in (("ALL", T), ("LONG", T[T.side == 1]), ("SHORT", T[T.side == -1])):
        d = (
            sub.groupby("date")
            .agg(
                n=("net", "size"),
                net=("net", "sum"),
                gross=("gross", "sum"),
                ctl=("ctl_net", "sum"),
            )
            .sort_index()
        )
        if d["n"].sum() == 0:
            continue
        m, lo, hi, _ = boot(d["n"].to_numpy(), d["net"].to_numpy())
        yr = sub.groupby(pd.DatetimeIndex(sub["date"]).year)["net"].mean() * 100
        yv = [float(yr.get(y, np.nan)) for y in YEARS]
        ctl = 100 * d["ctl"].sum() / d["n"].sum()
        ok = len(sub) >= 2000 and lo > 0 and sum(v > 0 for v in yv if v == v) >= 4 and 100 * m > ctl
        rows.append(
            {
                "group": name,
                "trades": len(sub),
                "per_day": len(sub) / T["date"].nunique(),
                "gross_pct": 100 * sub.gross.mean(),
                "cost_pct": 100 * sub.cost.mean(),
                "net_pct": 100 * m,
                "ci_lo": 100 * lo,
                "ci_hi": 100 * hi,
                "control_net_pct": ctl,
                "win_pct": 100 * sub.win.mean(),
                "avg_R": sub.R.mean(),
                **{f"net_{y}": v for y, v in zip(YEARS, yv, strict=True)},
                **{
                    f"x_{k}": 100 * (sub.reason == k).mean()
                    for k in ("stop", "target", "toofast", "time")
                },
                "held_min": 5 * sub.held.mean(),
                "verdict": "PASS" if ok else "FAIL",
            }
        )
    res = pd.DataFrame(rows)
    res.to_csv(a.out, index=False, float_format="%.4f")
    print(res.round(3).T.to_string())
    print(f"\ntotal {time.time() - t0:.0f}s; written {a.out}")


if __name__ == "__main__":
    main()
