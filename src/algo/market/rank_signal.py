# ruff: noqa: E501
"""The rank signal: a daily BUY / HOLD / WATCH / SELL call from the rule frozen on 2026-11-20 (research: scripts/study_fresh_technical.py; freeze record
data/research/fresh_technical/holdout_freeze.json, candidate fresh_technical_h20_rank_confirm2).
The rule, unchanged from the study. A LightGBM model reads 97 technical features (each stock's own price and volume, the market: Nifty 500, India VIX, the 10-year
G-sec index, breadth, and the US closes of the same calendar day) and scores how well each liquid stock should do against the others over the next 20 sessions,
counted from the next open. Each day the stocks are RANKED by that score (0 to 100; 100 = best). The portfolio holds at most 20 stocks:
  BUY   the best-ranked stocks not held, until 20 are held (bought at the next open);
  WATCH a held stock ranked below 75 (outside the top 25%) or no longer in the liquid universe: one sell signal;
  SELL  the second sell signal IN A ROW (sold at the next open); a day back inside the top 25% resets the count;
  HOLD  held, no sell signal.
The universe is each day's liquid stocks: close >= Rs 20, median 20-day traded value >= Rs 5 crore, at least 200 Kite bars (ETFs left out).
Walk-forward by construction: the model for a year was trained on every labelled row before it, the last 22 sessions before 1 January left out (a label
needs 21 sessions after its day). A day of 2025 uses exactly the model the frozen test read.
The call for a day needs that day's US close, which is published at about 02:30 IST, so it is made the next morning before the open (not in the evening).
Evidence, stated plainly: development 2019-2024 (walk-forward, real costs) 42.9% a year, Sharpe 1.92, worst fall -35%, against 23-26% for random picks under the
same rule; the frozen test on 2025-01-01 to 2026-11-13, read once on the owner's instruction outside the holdout policy's batch route: 25.1% a year (2025 +2.7%,
2026 +48%) against 4.0% for the Nifty 500 total return and -4% for random picks, worst fall -27% against -15%; about two years, not statistically conclusive,
and flattered by survivorship (every stock in the Kite history is listed today). Long only; a ranking, not a forecast of any one stock.
Nothing here reads the system clock: `now` is passed in."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import psycopg

from algo.market.rise_odds import Outcome

IST = ZoneInfo("Asia/Kolkata")
HORIZON = 20
MAX_POSITIONS = 20
KEEP_TOP = 75.0  # a held stock ranked below this has a sell signal
CONFIRM = 2  # sell signals in a row before a SELL
PURGE = HORIZON + 2  # sessions left out before 1 January when a year's model is trained
MIN_PRICE = 20.0
MIN_ADV = 5e7  # rupees: median 20-day traded value
MIN_BARS = 200
MIN_HISTORY = 60  # a stock with fewer bars is left out entirely (also from the breadth)
JUMP = 2.5  # a one-day move beyond x2.5 or /2.5 is an unadjusted corporate action: the bars before it are dropped
MIN_STOCKS = 30  # a day with fewer liquid stocks (a Diwali muhurat session) is not called; its rows still train the model, as in the study
HISTORY_FROM = date(2016, 1, 1)  # Kite's daily history begins here
TRAIN_FROM = date(2017, 1, 1)  # the first day a row may be in the table
SCORE_FROM = date(2019, 1, 1)  # the first walk-forward test year of the study
WARMUP_BARS = 600  # bars of each stock before the first day called that a scoring-only run works features out from (every window is <= 270 bars; the averages settle to float precision)
US_CLOSE_SEEN = time(
    3, 0
)  # IST, the morning after a session: a US fetch from then on has that calendar day's US close
MARKET = ("NIFTY 500", "NIFTY 50", "INDIA VIX", "NIFTY SMLCAP 250", "NIFTY GS 10YR")
US = ("SP500", "NASDAQ", "VIXUS")
LGB_PARAMS: dict[str, Any] = {
    "objective": "regression", "learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 5000, "feature_fraction": 0.6,
    "bagging_fraction": 0.5, "bagging_freq": 1, "lambda_l2": 10.0, "verbose": -1, "num_threads": 12, "seed": 7,
}  # fmt: skip
ROUNDS = 300
CS_RANK = (
    "r5",
    "r20",
    "r60",
    "r250",
    "mom_12_1",
    "vol60",
    "hi52",
    "v5_60",
    "rs60",
    "adv20",
    "d_sma200",
    "rsi14",
)
FEATURES = (
    "r1", "r2", "r3", "r5", "r10", "r20", "r60", "r120", "r250", "mom_12_1", "d_sma10", "d_sma20", "d_sma50", "d_sma100", "d_sma200", "sma50_slope",
    "sma200_slope", "sma50_over_200", "rsi2", "rsi14", "stoch14", "macd_h", "atr14p", "vol10", "vol20", "vol60", "vol_ratio", "bb_pctb", "bb_width", "hi52",
    "lo52", "days_since_hi52", "hi20", "lo20", "v1_20", "v5_60", "adv20", "tv_trend", "clv", "clv5", "gap", "range1", "body", "upwick", "lowick",
    "updown_vol20", "up_days20", "dd60", "skew60", "radj20", "beta60", "rs20", "rs60", "resid_vol60", "age", "m_r1", "m_r5", "m_r20", "m_r60", "m_dsma50",
    "m_dsma200", "m_vol20", "m_dd250", "m_small_vs_n500_20", "vix", "vix_ch5", "vix_pct250", "gsec_r20", "pct_above50", "pct_above200", "pct_newhi",
    "pct_up1", "cs_med_r20", "cs_disp_r20", "pct_up5", "sp_r1", "sp_r5", "sp_r20", "sp_dsma200", "nq_r1", "nq_r5", "nq_r20", "nq_dsma200", "vixus",
    "vixus_ch5", "cs_r5", "cs_r20", "cs_r60", "cs_r250", "cs_mom_12_1", "cs_vol60", "cs_hi52", "cs_v5_60", "cs_rs60", "cs_adv20", "cs_d_sma200", "cs_rsi14",
)  # fmt: skip


# --- features (the study's code, unchanged in substance) ---------------------------------------------------------------------------
def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Each stock's bars from its last implausible one-day jump on (no NSE band allows x2.5 or /2.5: an unadjusted corporate action)."""
    r = df.c / df.groupby("iid").c.shift(1)
    bad = df.loc[(r > JUMP) | (r < 1 / JUMP), ["iid", "d"]].groupby("iid").d.max()
    if bad.empty:
        return df.reset_index(drop=True)
    cut = df.iid.map(bad)
    return df[cut.isna() | (df.d >= cut)].reset_index(drop=True)


def _rsi(c: pd.Series, n: int) -> pd.Series:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def stock_features(g: pd.DataFrame, mret: pd.Series, before: int = 0) -> pd.DataFrame:
    """The stock-own features of ONE stock (columns iid, d, o, h, l, c, v; one row per session, oldest first), each known at that day's close, plus the
    20-session label (next open to the open 20 sessions after it; never a feature) and the facts the universe filter and the breadth need.
    `before`: how many of the stock's bars precede `g` (the bar count and the age read the whole history even when `g` is a recent window)."""
    c, o, h, lo, v = g.c, g.o, g.h, g.l, g.v
    lc = np.log(c)
    r1 = lc.diff()
    f = pd.DataFrame(index=g.index)
    for k in (1, 2, 3, 5, 10, 20, 60, 120, 250):
        f[f"r{k}"] = lc - lc.shift(k)
    f["mom_12_1"] = lc.shift(20) - lc.shift(250)
    for n in (10, 20, 50, 100, 200):
        f[f"d_sma{n}"] = c / c.rolling(n).mean() - 1
    s50, s200 = c.rolling(50).mean(), c.rolling(200).mean()
    f["sma50_slope"] = s50 / s50.shift(10) - 1
    f["sma200_slope"] = s200 / s200.shift(20) - 1
    f["sma50_over_200"] = s50 / s200 - 1
    f["rsi2"], f["rsi14"] = _rsi(c, 2), _rsi(c, 14)
    lo14, hi14 = lo.rolling(14).min(), h.rolling(14).max()
    f["stoch14"] = (c - lo14) / (hi14 - lo14).replace(0, np.nan)
    e12, e26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean()
    macd = e12 - e26
    f["macd_h"] = (macd - macd.ewm(span=9, adjust=False).mean()) / c
    tr = pd.concat([h - lo, (h - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    f["atr14p"] = tr.ewm(alpha=1 / 14, adjust=False).mean() / c
    for n in (10, 20, 60):
        f[f"vol{n}"] = r1.rolling(n).std()
    f["vol_ratio"] = f.vol10 / f.vol60
    sd20 = c.rolling(20).std()
    f["bb_pctb"] = (c - (c.rolling(20).mean() - 2 * sd20)) / (4 * sd20).replace(0, np.nan)
    f["bb_width"] = 4 * sd20 / c.rolling(20).mean()
    hi250, lo250 = h.rolling(250, min_periods=120).max(), lo.rolling(250, min_periods=120).min()
    f["hi52"], f["lo52"] = c / hi250 - 1, c / lo250 - 1
    f["days_since_hi52"] = (
        h.rolling(250, min_periods=120).apply(lambda x: len(x) - 1 - np.argmax(x), raw=True) / 250
    )
    f["hi20"], f["lo20"] = c / h.rolling(20).max() - 1, c / lo.rolling(20).min() - 1
    lv = np.log(v.replace(0, np.nan))
    f["v1_20"] = lv - np.log(v.rolling(20).mean())
    f["v5_60"] = np.log(v.rolling(5).mean()) - np.log(v.rolling(60).mean())
    tv = c * v
    f["adv20"] = np.log(tv.rolling(20).median())
    f["tv_trend"] = np.log(tv.rolling(20).mean()) - np.log(tv.rolling(120).mean())
    rng = (h - lo).replace(0, np.nan)
    f["clv"] = ((c - lo) / rng).fillna(0.5)
    f["clv5"] = f.clv.rolling(5).mean()
    f["gap"] = o / c.shift() - 1
    f["range1"] = (h - lo) / c
    f["body"] = (c - o) / c
    f["upwick"] = (h - np.maximum(o, c)) / c
    f["lowick"] = (np.minimum(o, c) - lo) / c
    f["updown_vol20"] = (v * (r1 > 0)).rolling(20).sum() / v.rolling(20).sum()
    f["up_days20"] = (r1 > 0).astype(float).rolling(20).mean()
    f["dd60"] = c / c.rolling(60).max() - 1
    f["skew60"] = r1.rolling(60).skew()
    f["radj20"] = f.r20 / (f.vol20 * np.sqrt(20))
    mr = pd.Series(mret.reindex(g.d).to_numpy(), index=g.index)
    f["beta60"] = r1.rolling(60).cov(mr) / mr.rolling(60).var()
    mlc = mr.fillna(0).cumsum()
    f["rs20"] = f.r20 - (mlc - mlc.shift(20))
    f["rs60"] = f.r60 - (mlc - mlc.shift(60))
    f["resid_vol60"] = (r1 - f.beta60 * mr).rolling(60).std()
    nbars = np.arange(1, len(g) + 1) + before
    f["age"] = np.log1p(
        np.minimum(nbars, 500)
    )  # a young-listing flag, capped so it never encodes the calendar
    f["adv_raw"] = tv.rolling(20).median()
    f["close"] = c
    f["nbars"] = nbars
    nd, no = g.d.shift(-1), o.shift(-1)
    span = (g.d.shift(-1 - HORIZON) - nd).dt.days
    f["y"] = (o.shift(-1 - HORIZON) / no - 1).where(
        span <= HORIZON * 2 + 10
    )  # no label across a long suspension
    f["iid"], f["d"] = g.iid.values, g.d.values
    f["above50"] = (c > s50).astype(float).where(s50.notna())
    f["above200"] = (c > s200).astype(float).where(s200.notna())
    f["newhi"] = (h >= hi250).astype(float).where(hi250.notna())
    return f


def market_features(mk: pd.DataFrame) -> pd.DataFrame:
    m = pd.DataFrame(index=mk.index)
    n5 = mk["NIFTY 500"].dropna()
    ln = np.log(n5)
    for k in (1, 5, 20, 60):
        m[f"m_r{k}"] = (ln - ln.shift(k)).reindex(m.index)
    m["m_dsma50"] = (n5 / n5.rolling(50).mean() - 1).reindex(m.index)
    m["m_dsma200"] = (n5 / n5.rolling(200).mean() - 1).reindex(m.index)
    m["m_vol20"] = ln.diff().rolling(20).std().reindex(m.index)
    m["m_dd250"] = (n5 / n5.rolling(250).max() - 1).reindex(m.index)
    sc = np.log(mk["NIFTY SMLCAP 250"].dropna())
    m["m_small_vs_n500_20"] = (sc - sc.shift(20)).reindex(m.index) - m.m_r20
    vix = mk["INDIA VIX"].dropna()
    m["vix"] = vix.reindex(m.index)
    m["vix_ch5"] = pd.Series(np.log(vix / vix.shift(5))).reindex(m.index)
    m["vix_pct250"] = vix.rolling(250, min_periods=100).rank(pct=True).reindex(m.index)
    gs = np.log(mk["NIFTY GS 10YR"].dropna())
    m["gsec_r20"] = (gs - gs.shift(20)).reindex(m.index)
    return m


def us_features(mk: pd.DataFrame, days: pd.DatetimeIndex) -> pd.DataFrame:
    """US closes of calendar day <= t (published before India's next open), as-of joined onto the Indian sessions."""
    u = pd.DataFrame(index=mk.index)
    for s, name in (("SP500", "sp"), ("NASDAQ", "nq")):
        x = np.log(mk[s].dropna())
        u[f"{name}_r1"], u[f"{name}_r5"], u[f"{name}_r20"] = (
            x.diff(),
            x - x.shift(5),
            x - x.shift(20),
        )
        u[f"{name}_dsma200"] = mk[s].dropna() / mk[s].dropna().rolling(200).mean() - 1
    vx = mk["VIXUS"].dropna()
    u["vixus"], u["vixus_ch5"] = vx, np.log(vx / vx.shift(5))
    u = u.dropna(how="all")
    u.index.name = "d"
    out = pd.merge_asof(pd.DataFrame({"d": days}), u.reset_index(), on="d", direction="backward")
    return out.set_index("d")


def build_table(
    bars: pd.DataFrame,
    mk: pd.DataFrame,
    *,
    from_day: date = TRAIN_FROM,
    score_from: date | None = None,
) -> pd.DataFrame:
    """One row per liquid stock and session from `from_day` on: the 97 features in FEATURES order, `y` (the 20-session return from the next open) and `q`
    (its rank among that day's stocks, the training label; NaN where the future is not known yet). `bars` is the whole history; with `score_from` each
    stock's features are worked out from WARMUP_BARS bars before that day only (much faster, the same values), its bar count still from the whole history."""
    bars = clean(bars.sort_values(["iid", "d"]).reset_index(drop=True))
    before = pd.Series(0, index=pd.Index([], dtype="int64"))
    if score_from is not None:
        pos = bars.groupby("iid").cumcount()
        start = (bars.d < pd.Timestamp(score_from)).groupby(bars.iid).transform("sum") - WARMUP_BARS
        early = pos < start
        before = bars[early].groupby("iid").size()
        bars = bars[~early].reset_index(drop=True)
    mret = np.log(mk["NIFTY 500"].dropna()).diff()
    parts, breadth = [], []
    for iid, g in bars.groupby("iid", sort=False):
        g = g.reset_index(drop=True)
        n_before = int(before.get(iid, 0))
        if len(g) + n_before < MIN_HISTORY:
            continue
        f = stock_features(g, mret, n_before)
        breadth.append(f[["d", "above50", "above200", "newhi", "r1", "r20"]])
        live = (
            (f.close >= MIN_PRICE)
            & (f.adv_raw >= MIN_ADV)
            & (f.nbars >= MIN_BARS)
            & (f.d >= pd.Timestamp(from_day))
        )
        f = f[live].drop(columns=["above50", "above200", "newhi"])
        parts.append(f.astype({k: "float32" for k in f.columns if k not in ("iid", "d")}))
    if not parts or all(p.empty for p in parts):
        return pd.DataFrame(columns=["iid", "d", *FEATURES, "close", "y", "q"])
    feat = pd.concat(parts, ignore_index=True)
    b = pd.concat(breadth)
    bd = b.groupby("d").agg(
        pct_above50=("above50", "mean"), pct_above200=("above200", "mean"), pct_newhi=("newhi", "mean"), pct_up1=("r1", lambda x: (x > 0).mean()),
        cs_med_r20=("r20", "median"), cs_disp_r20=("r20", lambda x: x.quantile(0.9) - x.quantile(0.1)),
    )  # fmt: skip
    bd["pct_up5"] = bd.pct_up1.rolling(5).mean()
    mf = market_features(mk).join(bd, how="outer")
    days = pd.DatetimeIndex(sorted(feat.d.unique()))
    mf = mf.reindex(days).join(us_features(mk, days))
    feat = feat.merge(mf.astype("float32"), left_on="d", right_index=True, how="left")
    by_day = feat.groupby("d")
    ranks = {f"cs_{k}": by_day[k].rank(pct=True).astype("float32") for k in CS_RANK}
    feat = pd.concat([feat, pd.DataFrame(ranks)], axis=1)
    feat["q"] = feat.groupby("d")["y"].rank(pct=True).astype("float32")
    return feat[["iid", "d", *FEATURES, "close", "y", "q"]].reset_index(drop=True)


# --- the model -----------------------------------------------------------------------------------------------------------------------
def train_cut(days: np.ndarray[Any, Any], year: int) -> pd.Timestamp | None:
    """Rows dated before this day train the model of `year`: 1 January less PURGE sessions (None: too little history before the year)."""
    i = int(np.searchsorted(days, np.datetime64(f"{year}-01-01"))) - PURGE
    return None if i < 0 else pd.Timestamp(days[i])


def fit(
    table: pd.DataFrame,
    cut: pd.Timestamp,
    params: dict[str, Any] | None = None,
    rounds: int = ROUNDS,
) -> tuple[Any, int]:
    import lightgbm as lgb

    tr = table[(table.d < cut) & table.q.notna()]
    p = {**LGB_PARAMS, **(params or {})}
    if len(tr) < 4 * p["min_data_in_leaf"]:
        return None, len(tr)
    ds = lgb.Dataset(tr[list(FEATURES)].to_numpy(np.float32), tr.q.to_numpy() - 0.5)
    return lgb.train(p, ds, num_boost_round=rounds), len(tr)


def score(model: Any, rows: pd.DataFrame) -> pd.DataFrame:
    """(day, iid, score, rank_pct) for every row; rank_pct ranks the stocks of the same day (100 = the best score)."""
    out = pd.DataFrame(
        {
            "day": rows.d.to_numpy(),
            "iid": rows.iid.to_numpy(),
            "score": model.predict(rows[list(FEATURES)].to_numpy(np.float32)),
        }
    )
    out["rank_pct"] = out.groupby("day")["score"].rank(pct=True) * 100
    return out


# --- the rule ------------------------------------------------------------------------------------------------------------------------
State = dict[int, tuple[date, int]]  # held stock -> (entry day, sell signals in a row so far)


def advance(day: date, ranked: pd.DataFrame, held: State) -> tuple[list[tuple[Any, ...]], State]:
    """One day of the rule. `ranked` has iid, score, rank_pct for the day's universe; `held` is the portfolio after the day before.
    Returns (rows, held after): one row (iid, score, rank_pct, action, in_position, entry_day, sell_signals) per ranked stock and per held stock
    that left the universe (no score, which counts as a sell signal)."""
    by_iid = {
        int(i): (float(s), float(r))
        for i, s, r in zip(ranked.iid, ranked.score, ranked.rank_pct, strict=True)
    }
    rows: list[tuple[Any, ...]] = []
    after: State = {}
    sold: set[int] = set()
    for iid, (entry, strikes) in held.items():
        s, r = by_iid.get(iid, (None, None))
        n = strikes + 1 if r is None or r < KEEP_TOP else 0
        if n >= CONFIRM:
            rows.append((iid, s, r, "SELL", False, None, n))
            sold.add(iid)
        else:
            after[iid] = (entry, n)
            rows.append((iid, s, r, "WATCH" if n else "HOLD", True, entry, n))
    room = MAX_POSITIONS - len(after)
    for iid in ranked.sort_values(["score", "iid"], ascending=[False, True]).iid.astype(int):
        if room <= 0:
            break
        if iid in held:
            continue
        after[iid] = (day, 0)
        room -= 1
        rows.append((iid, *by_iid[iid], "BUY", True, day, 0))
    done = {r[0] for r in rows}
    rows += [
        (i, s, r, "NONE", False, None, 0)
        for i, (s, r) in by_iid.items()
        if i not in done and i not in sold
    ]
    return rows, after


# --- data ----------------------------------------------------------------------------------------------------------------------------
def _copy(
    conn: psycopg.Connection, sql: str, params: tuple[Any, ...], names: list[str]
) -> pd.DataFrame:
    buf = io.BytesIO()
    with conn.cursor().copy(f"COPY ({sql}) TO STDOUT WITH CSV", params) as cp:
        for chunk in cp:
            buf.write(chunk)
    buf.seek(0)
    if not buf.getbuffer().nbytes:
        return pd.DataFrame(columns=names)
    return pd.read_csv(buf, names=names, header=None)


def load_bars(conn: psycopg.Connection, first: date, last: date) -> pd.DataFrame:
    """Kite's daily bars (the newest dataset version of each day) of every stock but the ETFs, `first` to `last` (IST days)."""
    df = _copy(
        conn,
        "SELECT DISTINCT ON (b.instrument_id, b.ts) b.instrument_id, (b.ts AT TIME ZONE 'Asia/Kolkata')::date, b.open::float8, b.high::float8, b.low::float8, b.close::float8, b.volume::float8"
        " FROM bar_1d b JOIN instrument i USING (instrument_id) WHERE b.source='kite' AND b.ts >= %s::date - 1 AND b.ts < %s::date + 2"
        " AND b.volume > 0 AND b.close > 0 AND NOT (i.symbol ILIKE '%%BEES%%' OR i.symbol ILIKE '%%ETF%%' OR coalesce(i.name, '') ILIKE '%%ETF%%')"
        " ORDER BY b.instrument_id, b.ts, b.dataset_version DESC",
        (first, last),
        ["iid", "d", "o", "h", "l", "c", "v"],
    )
    df["d"] = pd.to_datetime(df["d"])
    df = df[(df.d >= pd.Timestamp(first)) & (df.d <= pd.Timestamp(last))]
    return (
        df.astype({k: "float64" for k in ("o", "h", "l", "c", "v")})
        .sort_values(["iid", "d"])
        .reset_index(drop=True)
    )


def load_market(conn: psycopg.Connection, first: date, last: date) -> pd.DataFrame:
    """The index and US closes the features read, one column per series, by day."""
    idx = _copy(
        conn,
        "SELECT symbol, trade_date, close::float8 FROM index_bar_1d WHERE exchange='NSE' AND symbol = ANY(%s) AND trade_date >= %s AND trade_date <= %s",
        (list(MARKET), first - timedelta(days=730), last),
        ["s", "d", "c"],
    )
    us = _copy(
        conn,
        "SELECT symbol, day, close::float8 FROM global_daily WHERE symbol = ANY(%s) AND day <= %s",
        (list(US), last),
        ["s", "d", "c"],
    )
    allx = pd.concat([idx, us])
    allx["d"] = pd.to_datetime(allx["d"])
    mk = allx.pivot_table(index="d", columns="s", values="c").sort_index()
    return mk.reindex(columns=[*MARKET, *US])


def latest_bar_day(conn: psycopg.Connection) -> date | None:
    row = conn.execute(
        "SELECT max((ts AT TIME ZONE 'Asia/Kolkata')::date) FROM bar_1d WHERE source='kite'"
    ).fetchone()
    return None if row is None else row[0]


def ready_for(conn: psycopg.Connection, day: date, now: datetime) -> str | None:
    """Why `day` cannot be called yet (None: it can): its Nifty 500 close must be in, and a US fetch made after that calendar day's US close."""
    if (
        conn.execute(
            "SELECT 1 FROM index_bar_1d WHERE exchange='NSE' AND symbol='NIFTY 500' AND trade_date=%s",
            (day,),
        ).fetchone()
        is None
    ):
        return f"the Nifty 500 close of {day} is not loaded yet"
    seen = datetime.combine(day + timedelta(days=1), US_CLOSE_SEEN, IST)
    row = conn.execute("SELECT max(ingested_at) FROM global_daily WHERE symbol='SP500'").fetchone()
    if now < seen or row is None or row[0] is None or row[0] < seen:
        return f"the US close of {day} is not in yet (it is fetched in the morning, from 03:00 IST the next day)"
    return None


# --- storage -------------------------------------------------------------------------------------------------------------------------
def version_of(year: int) -> str:
    return f"rank1-{year}"


def save_model(
    conn: psycopg.Connection, model: Any, year: int, cut: date, n_rows: int, now: datetime
) -> str:
    text = model.model_to_string().encode()
    version = version_of(year)
    conn.execute(
        "INSERT INTO rank_signal_model (version, scores_year, train_before, trained_at, n_rows, features, payload, sha256) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (version) DO NOTHING",
        (version, year, cut, now, n_rows, list(FEATURES), text, hashlib.sha256(text).hexdigest()),
    )
    return version


def load_model(conn: psycopg.Connection, version: str) -> Any:
    import lightgbm as lgb

    row = conn.execute(
        "SELECT payload, sha256, features FROM rank_signal_model WHERE version=%s", (version,)
    ).fetchone()
    if row is None:
        raise KeyError(f"no rank-signal model {version}")
    payload, sha, names = bytes(row[0]), row[1], list(row[2])
    if hashlib.sha256(payload).hexdigest() != sha:
        raise ValueError(f"rank-signal model {version} does not match its stored hash")
    if names != list(FEATURES):
        raise ValueError(
            f"rank-signal model {version} was fitted on other features than the code builds now"
        )
    return lgb.Booster(model_str=payload.decode())


def _prior_state(conn: psycopg.Connection) -> State:
    """The portfolio after the newest stored day."""
    rows = conn.execute(
        "SELECT instrument_id, entry_day, sell_signals FROM rank_signal WHERE day = (SELECT max(day) FROM rank_signal) AND in_position"
    ).fetchall()
    return {int(i): (e, int(n)) for i, e, n in rows}


def _store(conn: psycopg.Connection, rows: list[tuple[Any, ...]]) -> int:
    cols = "day, instrument_id, score, rank_pct, action, in_position, entry_day, sell_signals, model_version"
    with conn.cursor().copy(f"COPY rank_signal ({cols}) FROM STDIN") as cp:
        for r in rows:
            cp.write_row(r)
    return len(rows)


# --- the daily run -------------------------------------------------------------------------------------------------------------------
def nightly(
    conn: psycopg.Connection,
    now: datetime,
    *,
    score_from: date = SCORE_FROM,
    params: dict[str, Any] | None = None,
    progress: Callable[[str], None] | None = None,
) -> Outcome:
    """Call every bar day not called yet (normally just the newest; the first run, every day from `score_from`), each with the model of its year, training
    a model first when it is missing, and carry the portfolio forward day by day. A year whose model cannot be trained is left out, never scored with a
    later model. The newest day waits for its Nifty 500 close and the US close of the same calendar day (`ready_for`)."""
    latest = latest_bar_day(conn)
    if latest is None:
        return Outcome("no_bars", "there are no Kite daily bars")
    last_done = conn.execute("SELECT max(day) FROM rank_signal").fetchone()[0]  # type: ignore[index]
    if last_done is not None and last_done >= latest:
        return Outcome("up_to_date", f"signals are already in for {latest}")
    why = ready_for(conn, latest, now)
    if why is not None:
        return Outcome("waiting", why)
    first = score_from if last_done is None else last_done + timedelta(days=1)
    say = progress or (lambda _m: None)
    years = range(first.year, latest.year + 1)
    have = {
        int(r[0])
        for r in conn.execute(
            "SELECT scores_year FROM rank_signal_model WHERE scores_year = ANY(%s)", (list(years),)
        ).fetchall()
    }
    train = any(y not in have for y in years)
    window = None if train else first
    bars = load_bars(
        conn, HISTORY_FROM, latest
    )  # the whole history: the jump guard and each stock's bar count need it
    table = build_table(bars, load_market(conn, HISTORY_FROM, latest), score_from=window)
    say(
        f"features: {len(table):,} rows" + ("" if window is None else f", worked out from {window}")
    )
    todo = table[(table.d >= pd.Timestamp(first)) & (table.d <= pd.Timestamp(latest))]
    if todo.empty:
        return Outcome(
            "too_little_history", "there are too few liquid stocks with enough bars to rank a day"
        )
    days = np.array(sorted(table.d.unique()))
    held = _prior_state(conn)
    out: list[tuple[Any, ...]] = []
    days_done: list[date] = []
    for year in sorted(set(todo.d.dt.year.astype(int).tolist())):
        version = version_of(year)
        if year not in have:
            cut = train_cut(days, year)
            model, n = (None, 0) if cut is None else fit(table, cut, params)
            if model is None:
                continue  # no model may score this year
            save_model(conn, model, year, cut.date(), n, now)  # type: ignore[union-attr]
            say(f"trained {version} on {n:,} rows before {cut.date()}")  # type: ignore[union-attr]
        sc = score(load_model(conn, version), todo[todo.d.dt.year == year])
        for day, g in sc.groupby("day"):
            if len(g) < MIN_STOCKS:
                continue
            d = pd.Timestamp(str(day)).date()
            rows, held = advance(d, g, held)
            out += [(d, i, s, r, a, p, e, n, version) for i, s, r, a, p, e, n in rows]
            days_done.append(d)
    if not days_done:
        return Outcome("too_little_history", "there is too little history to train a model")
    n = _store(conn, out)
    return Outcome(
        "scored",
        f"{n} signals for {len(days_done)} day{'s' if len(days_done) != 1 else ''} up to {max(days_done)}",
    )


def backfill(conn: psycopg.Connection, since: date, now: datetime, **kw: Any) -> Outcome:
    """The history again from `since` (every stored signal on or after it is dropped first), so the portfolio is one unbroken walk-forward run from that day on."""
    conn.execute("DELETE FROM rank_signal WHERE day >= %s", (since,))
    return nightly(conn, now, score_from=since, **kw)
