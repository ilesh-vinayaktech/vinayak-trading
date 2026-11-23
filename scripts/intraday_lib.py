# ruff: noqa: E501, E741
"""Intraday feature registry + intraday strategy JSON + trade simulator, on 5-minute bars (arrays days x 75; slot 0 = 09:15-09:20 IST).
Used by scripts/study_intraday_json.py. Research code, not the product's DSL (which is daily, long-only, no stops).

FEATURES: name -> (days x 75) array. The value at slot i uses bars 0..i of that day and EARLIER days only (checked by `selfcheck`: scramble every bar after slot k of one day, nothing at or before k may move).
Price distances are in PERCENT (1.0 = 1%). 'ATR' = 14-bar Wilder average true range of the 5-minute bars, in percent of price.

STRATEGY JSON (one object):
 strategy_id, version, description, side LONG|SHORT,
 entry: {"all"|"any": [{"feature", "op" (> >= < <= CROSSES_ABOVE CROSSES_BELOW), "value"}]},
 window: {"from": "09:30", "to": "14:30"}  -- the signal is read at the CLOSE of a 5-minute bar whose end time is inside it; the trade enters at the OPEN of the next bar,
 exit: {"stop_pct" | "stop_atr", "target_pct" | "target_atr" | "target_r", "trail_atr", "signal": {"all"|"any": [...]}, "time": "15:10"}  -- "time" is required (intraday MIS: nothing is carried overnight).
   stop/target are fixed at entry from the signal bar's ATR; the stop is checked first when one bar touches both; a gap through the stop exits at that bar's open. trail_atr: the stop follows the best high (low for shorts) reached, minus that distance, updated at each bar close.
   signal exit: when the condition holds at a bar's close the trade leaves at the next bar's open.
 max_trades_per_day: per stock, default 1 (a new signal is taken only after the earlier trade of that day has exited).
Costs: owner's intraday charge list (`intraday_charges`) + slippage 5 bps + 5 bps per 1% of the last hour's traded value, each side."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

NB = 75
OPS = (">", ">=", "<", "<=", "CROSSES_ABOVE", "CROSSES_BELOW")


def sh(x: np.ndarray, n: int = 1) -> np.ndarray:
    """Value n bars earlier on the same day (NaN for the first n bars)."""
    y = np.full_like(x, np.nan, dtype="float64")
    y[:, n:] = x[:, :-n]
    return y


def dshift(x: np.ndarray, n: int = 1) -> np.ndarray:
    """Value n days earlier along axis 0 (NaN at the start)."""
    y = np.full_like(x, np.nan, dtype="float64")
    y[n:] = x[:-n]
    return y


def prepare(z: Any) -> tuple[np.ndarray, ...]:
    c = pd.Series(z["c"].ravel()).ffill().bfill().to_numpy().reshape(z["c"].shape)
    f = lambda k: np.where(np.isnan(z[k]), c, z[k])  # noqa: E731  a bar with no trade: flat at the last close
    return f("o"), f("h"), f("l"), c, np.nan_to_num(z["v"]), z["days"]


def wilder(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def features(
    O: np.ndarray, H: np.ndarray, L: np.ndarray, C: np.ndarray, V: np.ndarray
) -> dict[str, np.ndarray]:
    D = C.shape[0]
    F: dict[str, np.ndarray] = {}
    shp = (D, NB)
    st = lambda a: pd.Series(a.ravel())  # noqa: E731
    un = lambda s: s.to_numpy(dtype="float64").reshape(shp)  # noqa: E731
    cs, hs, ls = st(C), st(H), st(L)
    pc = cs.shift(1)
    idx = np.broadcast_to(np.arange(NB), shp)
    F["mins_since_open"] = (idx + 1) * 5.0
    # --- returns over 5/15/30/60 minutes and since the open
    for n, nm in ((1, "ret_5m"), (3, "ret_15m"), (6, "ret_30m"), (12, "ret_60m")):
        F[nm] = (C / sh(C, n) - 1) * 100
    F["ret_open_pct"] = (C / O[:, [0]] - 1) * 100
    # --- previous day levels, gap, pivots, daily context (split / bonus days are masked: a >25% day-to-day move is not trusted)
    dC, dH, dL = C[:, -1], H.max(1), L.min(1)
    pdc, pdh, pdl = dshift(dC), dshift(dH), dshift(dL)
    gap = (O[:, 0] / pdc - 1) * 100
    bad = np.abs(gap) > 25
    dret = dshift(np.abs(np.log(dC / dshift(dC))))  # through the PREVIOUS day only
    bad50 = (
        pd.Series((np.nan_to_num(dret) > 0.25).astype(float))
        .rolling(50, min_periods=1)
        .max()
        .to_numpy()
        > 0
    )
    col = lambda a: np.broadcast_to(a[:, None], shp)  # noqa: E731
    F["gap_pct"] = col(np.where(bad, np.nan, gap)).copy()
    pdc_, pdh_, pdl_ = (np.where(bad, np.nan, a) for a in (pdc, pdh, pdl))
    F["prev_high_dist_pct"] = (C / col(pdh_) - 1) * 100
    F["prev_low_dist_pct"] = (C / col(pdl_) - 1) * 100
    F["prev_close_dist_pct"] = (C / col(pdc_) - 1) * 100
    P = (pdh_ + pdl_ + pdc_) / 3
    F["pivot_dist_pct"] = (C / col(P) - 1) * 100
    F["r1_dist_pct"] = (C / col(2 * P - pdl_) - 1) * 100
    F["s1_dist_pct"] = (C / col(2 * P - pdh_) - 1) * 100
    bc = (pdh_ + pdl_) / 2
    F["cpr_width_pct"] = col(np.abs((2 * P - bc) - bc) / P * 100).copy()
    F["prev_day_ret_pct"] = col(
        np.where(bad | bad50, np.nan, (pdc / dshift(dC, 2) - 1) * 100)
    ).copy()
    drange = pd.Series((dH - dL) / dC * 100).shift(1).rolling(14, min_periods=10).mean().to_numpy()
    datr = np.where(bad50, np.nan, drange)
    F["daily_atr_pct"] = col(datr).copy()
    for n in (20, 50):
        m = pd.Series(dC).shift(1).rolling(n, min_periods=n).mean().to_numpy()
        F[f"daily_sma{n}_dist_pct"] = col(np.where(bad50, np.nan, (pdc / m - 1) * 100)).copy()
    F["gap_atr"] = F["gap_pct"] / F["daily_atr_pct"]
    F["ret_open_atr"] = F["ret_open_pct"] / F["daily_atr_pct"]
    # --- opening range breakouts (the range of the first 5/15/30/60 minutes; defined from the bar that completes it)
    for k, nm in ((1, "orb5"), (3, "orb15"), (6, "orb30"), (12, "orb60")):
        hi, lo = col(H[:, :k].max(1)), col(L[:, :k].min(1))
        ok = idx >= k
        F[f"{nm}_high_dist_pct"] = np.where(ok, (C / hi - 1) * 100, np.nan)
        F[f"{nm}_low_dist_pct"] = np.where(ok, (C / lo - 1) * 100, np.nan)
    # --- day range so far
    dhi, dlo = np.maximum.accumulate(H, 1), np.minimum.accumulate(L, 1)
    F["dist_day_high_pct"] = (C / dhi - 1) * 100
    F["dist_day_low_pct"] = (C / dlo - 1) * 100
    F["range_pos_day"] = (C - dlo) / np.where(dhi > dlo, dhi - dlo, np.nan)
    F["day_range_atr"] = (dhi - dlo) / C * 100 / F["daily_atr_pct"]
    F["new_day_high"] = np.where(idx >= 6, (C > sh(dhi, 1)).astype(float), np.nan)
    F["new_day_low"] = np.where(idx >= 6, (C < sh(dlo, 1)).astype(float), np.nan)
    # --- VWAP (typical price, from the open)
    cumV = np.cumsum(V, 1)
    vwap = np.cumsum((H + L + C) / 3 * V, 1) / np.where(cumV > 0, cumV, np.nan)
    F["vwap_dist_pct"] = (C / vwap - 1) * 100
    F["vwap_slope_pct"] = (vwap / sh(vwap, 3) - 1) * 100
    # --- relative volume: today so far / the same slots of the 20 earlier days; one bar / its slot
    rc = pd.DataFrame(cumV).shift(1).rolling(20, min_periods=10).mean().to_numpy()
    rb = pd.DataFrame(V).shift(1).rolling(20, min_periods=10).mean().to_numpy()
    F["relvol_cum"] = cumV / np.where(rc > 0, rc, np.nan)
    F["relvol_bar"] = V / np.where(rb > 0, rb, np.nan)
    # --- indicators on the 5-minute stream (carried across days; a warm-up of 100 bars is blanked)
    warm = np.arange(D * NB).reshape(shp) < 100
    pos = lambda s: np.where(warm, np.nan, un(s))  # noqa: E731
    delta = cs.diff()
    for n in (2, 7, 14):
        g, lo_ = wilder(delta.clip(lower=0), n), wilder((-delta).clip(lower=0), n)
        F[f"rsi_{n}"] = pos(100 - 100 / (1 + g / lo_.replace(0, np.nan)))
    e = {n: cs.ewm(span=n, adjust=False).mean() for n in (9, 12, 20, 21, 26, 50)}
    for n in (9, 20, 21, 50):
        F[f"ema{n}_dist_pct"] = pos((cs / e[n] - 1) * 100)
    F["ema_9_21_pct"] = pos((e[9] / e[21] - 1) * 100)
    F["ema_20_50_pct"] = pos((e[20] / e[50] - 1) * 100)
    macd = e[12] - e[26]
    F["macd_hist_pct"] = pos((macd - macd.ewm(span=9, adjust=False).mean()) / cs * 100)
    F["macd_line_pct"] = pos(macd / cs * 100)
    m20, s20 = cs.rolling(20).mean(), cs.rolling(20).std()
    F["bb_pctb"] = pos((cs - (m20 - 2 * s20)) / (4 * s20).replace(0, np.nan))
    F["bb_width_pct"] = pos(4 * s20 / m20 * 100)
    tr = pd.concat([hs - ls, (hs - pc).abs(), (ls - pc).abs()], axis=1).max(axis=1)
    atr = wilder(tr, 14)
    F["atr_pct_14"] = pos(atr / cs * 100)
    up, dn = hs.diff(), -ls.diff()
    pdm, mdm = ((up > dn) & (up > 0)) * up, ((dn > up) & (dn > 0)) * dn
    pdi, mdi = 100 * wilder(pdm, 14) / atr, 100 * wilder(mdm, 14) / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    F["adx_14"], F["plus_di_14"], F["minus_di_14"] = pos(wilder(dx, 14)), pos(pdi), pos(mdi)
    lo14, hi14 = ls.rolling(14).min(), hs.rolling(14).max()
    F["stoch_k_14"] = pos(100 * (cs - lo14) / (hi14 - lo14).replace(0, np.nan))
    tp = (hs + ls + cs) / 3
    mad = tp.rolling(20).apply(lambda w: np.abs(w - w.mean()).mean(), raw=True)
    F["cci_20"] = pos((tp - tp.rolling(20).mean()) / (0.015 * mad))
    for n in (10, 20):
        F[f"donchian{n}_high_dist_pct"] = pos((cs / hs.shift(1).rolling(n).max() - 1) * 100)
        F[f"donchian{n}_low_dist_pct"] = pos((cs / ls.shift(1).rolling(n).min() - 1) * 100)
    # --- one-bar shape
    F["bar_close_pos"] = (C - L) / np.where(H > L, H - L, np.nan)
    F["bar_range_atr"] = (H - L) / C * 100 / F["atr_pct_14"]
    F["bar_body_pct"] = (C / O - 1) * 100
    return F


def _cond(F: dict[str, np.ndarray], c: dict[str, Any]) -> np.ndarray:
    x, v, op = F[c["feature"]], float(c["value"]), c["op"]
    with np.errstate(invalid="ignore"):
        if op == ">":
            return x > v
        if op == ">=":
            return x >= v
        if op == "<":
            return x < v
        if op == "<=":
            return x <= v
        p = sh(x, 1)
        return (p <= v) & (x > v) if op == "CROSSES_ABOVE" else (p >= v) & (x < v)


def group(F: dict[str, np.ndarray], g: dict[str, Any]) -> np.ndarray:
    mode = "all" if "all" in g else "any"
    parts = [_cond(F, c) for c in g[mode]]
    return np.logical_and.reduce(parts) if mode == "all" else np.logical_or.reduce(parts)


def hhmm(s: str) -> int:
    """Slot index of the bar whose END time is s (09:20 -> 0, 15:30 -> 74)."""
    h, m = s.split(":")
    return (int(h) * 60 + int(m) - 555) // 5 - 1


def validate(s: dict[str, Any], known: set[str]) -> None:
    for k in ("strategy_id", "description", "side", "entry", "window", "exit"):
        assert k in s, f"{s.get('strategy_id')}: missing {k}"
    assert s["side"] in ("LONG", "SHORT")
    assert "time" in s["exit"], f"{s['strategy_id']}: exit.time is required (no overnight)"
    assert set(s["exit"]) <= {
        "stop_pct",
        "stop_atr",
        "target_pct",
        "target_atr",
        "target_r",
        "trail_atr",
        "signal",
        "time",
    }
    assert sum(k in s["exit"] for k in ("target_pct", "target_atr", "target_r")) <= 1
    assert sum(k in s["exit"] for k in ("stop_pct", "stop_atr")) <= 1
    assert "target_r" not in s["exit"] or any(k in s["exit"] for k in ("stop_pct", "stop_atr"))
    groups = [s["entry"]] + ([s["exit"]["signal"]] if "signal" in s["exit"] else [])
    for g in groups:
        assert ("all" in g) != ("any" in g)
        for c in g.get("all", g.get("any")):
            assert c["op"] in OPS and c["feature"] in known, (
                f"{s['strategy_id']}: bad condition {c}"
            )
    assert hhmm(s["window"]["from"]) >= 0 and hhmm(s["window"]["to"]) < NB


def load_strategies(path: str, known: set[str]) -> list[dict[str, Any]]:
    out = json.loads(open(path).read())
    ids = [s["strategy_id"] for s in out]
    assert len(ids) == len(set(ids)), "duplicate strategy_id"
    for s in out:
        validate(s, known)
    return out


def intraday_charges(order: float) -> float:
    """Round-trip statutory + broker charges of one intraday order of `order` rupees as a fraction of its value (the owner's list: Rs 82.68 for Rs 1,00,000)."""
    brokerage = 2 * min(0.0003 * order, 20.0)
    exch, sebi = 0.0000307 * 2 * order, 10 / 1e7 * 2 * order
    gst = 0.18 * (brokerage + exch + sebi)
    return (brokerage + 0.00025 * order + exch + 0.00003 * order + sebi + gst) / order


assert abs(intraday_charges(100_000) * 100_000 - 82.68) < 0.05


def simulate(
    s: dict[str, Any],
    F: dict[str, np.ndarray],
    O: np.ndarray,
    H: np.ndarray,
    L: np.ndarray,
    C: np.ndarray,
    V: np.ndarray,
    charges: float,
    order: float,
) -> pd.DataFrame:
    """Trades of one strategy on one stock: columns day (row index), slot (signal bar), gross, cost, reason, held. Gross is the signed price return (a short gains when the price falls)."""
    ex, long = s["exit"], s["side"] == "LONG"
    sgn = 1 if long else -1
    sig = group(F, s["entry"])
    w0, w1, tx = hhmm(s["window"]["from"]), hhmm(s["window"]["to"]), hhmm(ex["time"])
    sig[:, :w0] = False
    sig[:, w1 + 1 :] = False
    sig[:, tx:] = False  # a signal at or after the time exit has no bar left to enter on
    ext = group(F, ex["signal"]) if "signal" in ex else None
    atr = F["atr_pct_14"]
    tv = np.cumsum(C * V, 1)
    maxn = int(s.get("max_trades_per_day", 1))
    rows = []
    for d in np.flatnonzero(sig.any(1)):
        n, i = 0, 0
        while n < maxn and i < tx:
            hit = np.flatnonzero(sig[d, i:])
            if hit.size == 0:
                break
            i0 = i + int(hit[0])
            a = atr[d, i0]
            if ("stop_atr" in ex or "target_atr" in ex or "trail_atr" in ex) and not np.isfinite(a):
                i = i0 + 1
                continue
            e = O[d, i0 + 1]
            sd = (
                ex["stop_pct"] / 100
                if "stop_pct" in ex
                else ex["stop_atr"] * a / 100
                if "stop_atr" in ex
                else None
            )
            tg = (
                ex["target_pct"] / 100
                if "target_pct" in ex
                else ex["target_atr"] * a / 100
                if "target_atr" in ex
                else ex["target_r"] * sd
                if "target_r" in ex
                else None
            )
            stop = e * (1 - sgn * sd) if sd else None
            tgt = e * (1 + sgn * tg) if tg else None
            trail = ex["trail_atr"] * a / 100 * e if "trail_atr" in ex else None
            best = e
            px, reason, j = None, "time", tx
            for j in range(i0 + 1, tx + 1):
                o_, h_, l_ = O[d, j], H[d, j], L[d, j]
                if stop is not None:  # stop first when a bar touches both
                    if long and l_ <= stop:
                        px, reason = min(o_, stop), "stop"
                    elif not long and h_ >= stop:
                        px, reason = max(o_, stop), "stop"
                    if px is not None:
                        break
                if tgt is not None:
                    if long and h_ >= tgt:
                        px, reason = max(o_, tgt), "target"
                    elif not long and l_ <= tgt:
                        px, reason = min(o_, tgt), "target"
                    if px is not None:
                        break
                if trail is not None:
                    best = max(best, h_) if long else min(best, l_)
                    t_ = best - trail if long else best + trail
                    stop = t_ if stop is None else max(stop, t_) if long else min(stop, t_)
                if ext is not None and ext[d, j] and j < tx:
                    px, reason, j = O[d, j + 1], "signal", j + 1
                    break
            if px is None:
                px, j = C[d, tx], tx
            t60 = tv[d, i0] - (tv[d, i0 - 12] if i0 >= 12 else 0.0)
            slip = min(5 + 500 * order / max(t60, 1.0), 1000) / 1e4
            rows.append((d, i0, sgn * (px / e - 1), charges + 2 * slip, reason, j - i0))
            n += 1
            i = j + 1
    return pd.DataFrame(rows, columns=["day", "slot", "gross", "cost", "reason", "held"])


def selfcheck(O: np.ndarray, H: np.ndarray, L: np.ndarray, C: np.ndarray, V: np.ndarray) -> None:
    """Scramble every bar after slot k of one day: no feature of earlier days, nor of that day up to slot k, may change."""
    base = features(O, H, L, C, V)
    j, rng = C.shape[0] // 2, np.random.default_rng(1)
    for k in (5, 20, 40):
        O2, H2, L2, C2, V2 = (x.copy() for x in (O, H, L, C, V))
        for x in (O2, H2, L2, C2):
            x[j, k + 1 :] *= rng.uniform(0.5, 1.5, NB - k - 1)
        V2[j, k + 1 :] = rng.uniform(0, 1e6, NB - k - 1)
        new = features(O2, H2, L2, C2, V2)
        for name, b in base.items():
            n = new[name]
            assert np.allclose(b[:j], n[:j], equal_nan=True) and np.allclose(
                b[j, : k + 1], n[j, : k + 1], equal_nan=True
            ), f"LOOK-AHEAD in {name} at slot {k}"


# ---------------------------------------------------------------------------------------------------------------------------------------------
# Scale-in positions (long only): a fixed number of SHARES entered in tranches, each tranche its own order.
# JSON: "position": {"tranches": [500, 300, 200], "confirm": [{"move_atr": 1.0, "all": [cond...]}, {"move_atr": 2.0, "all": [...]}]}
#   tranche 1 enters at the open after the entry signal; tranche k+1 needs the NEXT confirm: the close is at least move_atr ATRs above the FIRST entry price AND (optional) the conditions hold;
#   it is bought at the next bar's open (skipped if that open is already at or under the stop). Stop / target / trail are fixed from the first entry and cover the whole position; the exit is ONE sell order.
# Costs are per order in rupees: brokerage min(0.03%, Rs 20), STT 0.025% on the sell, NSE 0.00307%, stamp 0.003% on the buy, SEBI Rs 10/crore, GST 18% on brokerage+exchange+SEBI; slippage 5 bps + 5 bps per 1% of the last hour's traded value, each order.
def leg_charges(v: float, sell: bool) -> float:
    brok, exch, sebi = min(0.0003 * v, 20.0), 0.0000307 * v, 1e-6 * v
    return brok + exch + sebi + 0.18 * (brok + exch + sebi) + (0.00025 * v if sell else 0.00003 * v)


assert (
    abs(
        leg_charges(100_000, False)
        + leg_charges(100_000, True)
        - intraday_charges(100_000) * 100_000
    )
    < 1e-6
)


def _slip(v: float, t60: float) -> float:
    return v * min(5 + 500 * v / max(t60, 1.0), 1000) / 1e4


def simulate_scaled(
    s: dict[str, Any],
    F: dict[str, np.ndarray],
    O: np.ndarray,
    H: np.ndarray,
    L: np.ndarray,
    C: np.ndarray,
    V: np.ndarray,
) -> pd.DataFrame:
    """One position per stock per day. Columns: day, slot, buy_value, gross, cost, net, held, reason, ntr (tranches filled). Rupee amounts."""
    ex, pos = s["exit"], s["position"]
    tr, conf = pos["tranches"], pos.get("confirm", [])
    sig = group(F, s["entry"])
    w0, w1, tx = hhmm(s["window"]["from"]), hhmm(s["window"]["to"]), hhmm(ex["time"])
    sig[:, :w0] = False
    sig[:, w1 + 1 :] = False
    sig[:, tx:] = False
    ext = group(F, ex["signal"]) if "signal" in ex else None
    cond = [group(F, {"all": c["all"]}) if c.get("all") else np.ones_like(sig) for c in conf]
    atr, tv = F["atr_pct_14"], np.cumsum(C * V, 1)
    t60 = lambda d, j: tv[d, j] - (tv[d, j - 12] if j >= 12 else 0.0)  # noqa: E731
    rows = []
    for d in np.flatnonzero(sig.any(1)):
        for i0 in np.flatnonzero(sig[d]):
            if np.isfinite(atr[d, i0]):
                break
        else:
            continue
        a = atr[d, i0]
        e = O[d, i0 + 1]
        fills = [(e, tr[0], t60(d, i0))]
        sd = (
            ex["stop_pct"] / 100
            if "stop_pct" in ex
            else ex["stop_atr"] * a / 100
            if "stop_atr" in ex
            else None
        )
        tg = (
            ex["target_pct"] / 100
            if "target_pct" in ex
            else ex["target_atr"] * a / 100
            if "target_atr" in ex
            else ex["target_r"] * sd
            if "target_r" in ex
            else None
        )
        stop = e * (1 - sd) if sd else None
        tgt = e * (1 + tg) if tg else None
        trail = ex["trail_atr"] * a / 100 * e if "trail_atr" in ex else None
        best, nk, pend = e, 1, False
        px, reason, j = None, "time", tx
        for j in range(i0 + 1, tx + 1):
            if (
                pend
            ):  # a confirmed tranche is bought at this bar's open, before the bar's stop check
                if stop is None or O[d, j] > stop:
                    fills.append((O[d, j], tr[nk], t60(d, j - 1)))
                    nk += 1
                pend = False
            o_, h_, l_ = O[d, j], H[d, j], L[d, j]
            if stop is not None and l_ <= stop:
                px, reason = min(o_, stop), "stop"
                break
            if tgt is not None and h_ >= tgt:
                px, reason = max(o_, tgt), "target"
                break
            if trail is not None:
                best = max(best, h_)
                t_ = best - trail
                stop = t_ if stop is None else max(stop, t_)
            if ext is not None and ext[d, j] and j < tx:
                px, reason, j = O[d, j + 1], "signal", j + 1
                break
            if (
                nk < len(tr)
                and j + 1 <= tx
                and C[d, j] >= e * (1 + conf[nk - 1]["move_atr"] * a / 100)
                and cond[nk - 1][d, j]
            ):
                pend = True
        if px is None:
            px, j = C[d, tx], tx
        shares = sum(f[1] for f in fills)
        buy = sum(f[0] * f[1] for f in fills)
        sell = shares * px
        cost = (
            sum(leg_charges(f[0] * f[1], False) + _slip(f[0] * f[1], f[2]) for f in fills)
            + leg_charges(sell, True)
            + _slip(sell, t60(d, max(j - 1, 0)))
        )
        gross = sell - buy
        rows.append(
            (
                d,
                i0,
                buy,
                gross,
                cost,
                gross - cost,
                j - i0,
                reason,
                len(fills),
                F["relvol_cum"][d, i0],
            )
        )
    return pd.DataFrame(
        rows,
        columns=[
            "day",
            "slot",
            "buy_value",
            "gross",
            "cost",
            "net",
            "held",
            "reason",
            "ntr",
            "relvol",
        ],
    )
