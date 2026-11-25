# ruff: noqa: E501
"""Fresh technical study (2026-11-20): can daily price/volume data say which stocks will rise or fall, after real costs?
Prices: Kite daily bars only (split-adjusted by Kite), newest dataset_version per day. Costs: the verified Zerodha delivery
schedules in the database (cost_schedule) via the platform's compute_charges, plus 5 bps slippage per side.
Development window only: every bar query stops before 2025-01-01 (the protected holdout starts there).
Signals are computed after the close of day t and traded at the open of t+1; US closes of calendar day t are known by then.
usage: study_fresh_technical.py features | ic | backtest | all"""

from __future__ import annotations

import io
import json
import os
import sys
import time
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from algo.research import slot  # noqa: E402

DEV_END = "2025-01-01"  # exclusive: the protected holdout starts here
HOLDOUT_END = "2026-11-13"  # config/research_holdout.json
END = os.environ.get(
    "STUDY_END", DEV_END
)  # exclusive read limit; set past DEV_END only for the frozen final test
OUT = (
    ROOT
    / "data"
    / "research"
    / ("fresh_technical" if END == DEV_END else f"fresh_technical_to_{END}")
)
OUT.mkdir(parents=True, exist_ok=True)
HORIZONS = (5, 10, 20)
TEST_YEARS = (2019, 2020, 2021, 2022, 2023, 2024)
MIN_PRICE, MIN_ADV, MIN_BARS = (
    20.0,
    5e7,
    200,
)  # Rs 20, Rs 5 crore median 20-day traded value, 200 bars of history
SLIP_BPS = float(os.environ.get("STUDY_SLIP_BPS", "5"))
T0 = time.time()


def log(*a: object) -> None:
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def conn() -> psycopg.Connection:
    env = dict(os.environ)
    for line in (ROOT / ".env").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env.setdefault(k, v)
    return psycopg.connect(env["ALGO_DB_URL"].replace("postgresql+psycopg://", "postgresql://"))


def copy_df(c: psycopg.Connection, sql: str, names: list[str]) -> pd.DataFrame:
    buf = io.BytesIO()
    with c.cursor().copy(f"COPY ({sql}) TO STDOUT WITH CSV") as cp:
        for chunk in cp:
            buf.write(chunk)
    buf.seek(0)
    return pd.read_csv(buf, names=names, header=None)


# ---------------------------------------------------------------- data
def load_bars(c: psycopg.Connection) -> pd.DataFrame:
    sql = (
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, high::float8, low::float8, close::float8, volume::float8"
        f" FROM bar_1d WHERE source='kite' AND ts < '{END}' AND volume > 0 AND close > 0 ORDER BY instrument_id, ts, dataset_version DESC"
    )
    df = copy_df(c, sql, ["iid", "d", "o", "h", "l", "c", "v"])
    df["d"] = pd.to_datetime(df["d"])
    etf = {
        r[0]
        for r in c.execute(
            "SELECT instrument_id FROM instrument WHERE symbol ILIKE '%%BEES%%' OR symbol ILIKE '%%ETF%%' OR name ILIKE '%%ETF%%'"
        )
    }
    df = df[~df.iid.isin(etf)]
    for k in ("o", "h", "l", "c", "v"):
        df[k] = df[k].astype("float64")
    return df.sort_values(["iid", "d"]).reset_index(drop=True)


def load_market(c: psycopg.Connection) -> pd.DataFrame:
    idx = copy_df(
        c,
        "SELECT symbol, trade_date, close::float8 FROM index_bar_1d WHERE exchange='NSE' AND symbol IN ('NIFTY 500','NIFTY 50','INDIA VIX','NIFTY SMLCAP 250','NIFTY GS 10YR') "
        f"AND trade_date < '{END}' AND trade_date >= '2014-01-01'",
        ["s", "d", "c"],
    )
    glob = copy_df(
        c,
        f"SELECT symbol, day, close::float8 FROM global_daily WHERE symbol IN ('SP500','NASDAQ','VIXUS') AND day < '{END}'",
        ["s", "d", "c"],
    )
    tri = copy_df(
        c,
        f"SELECT observation_date, close_value::float8 FROM benchmark_observation WHERE benchmark_id=8 AND observation_date < '{END}'",
        ["d", "c"],
    )
    tri["s"] = "N500TRI"
    allx = pd.concat([idx, glob, tri])
    allx["d"] = pd.to_datetime(allx["d"])
    return allx.pivot_table(index="d", columns="s", values="c").sort_index()


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Drop each stock's bars before its last implausible one-day jump (x2.5 or /2.5: no NSE band allows it, so it is an
    unadjusted corporate action) and stocks with too little history."""
    r = df.c / df.groupby("iid").c.shift(1)
    bad = df.loc[(r > 2.5) | (r < 0.4), ["iid", "d"]].groupby("iid").d.max()
    cut = df.iid.map(bad)
    keep = cut.isna() | (df.d >= cut)
    log(f"jump cleaning: {len(bad)} stocks had a jump, dropped {int((~keep).sum())} rows before it")
    return df[keep].reset_index(drop=True)


# ---------------------------------------------------------------- features
def rsi(c: pd.Series, n: int) -> pd.Series:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def stock_features(g: pd.DataFrame, mret: pd.Series) -> pd.DataFrame:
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
    f["rsi2"], f["rsi14"] = rsi(c, 2), rsi(c, 14)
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
    m = mret.reindex(g.d).to_numpy()
    mr = pd.Series(m, index=g.index)
    cov = r1.rolling(60).cov(mr)
    f["beta60"] = cov / mr.rolling(60).var()
    mlc = mr.fillna(0).cumsum()
    f["rs20"] = f.r20 - (mlc - mlc.shift(20))
    f["rs60"] = f.r60 - (mlc - mlc.shift(60))
    f["resid_vol60"] = (r1 - f.beta60 * mr).rolling(60).std()
    f["age"] = np.log1p(np.arange(len(g)))
    # labels and the facts the universe filter needs
    f["adv_raw"] = tv.rolling(20).median()
    f["close"] = c
    f["nbars"] = np.arange(1, len(g) + 1)
    nd, no = g.d.shift(-1), o.shift(-1)
    for hz in HORIZONS:
        exit_o, exit_d = o.shift(-1 - hz), g.d.shift(-1 - hz)
        span = (exit_d - nd).dt.days
        y = exit_o / no - 1
        f[f"y{hz}"] = y.where(span <= hz * 2 + 10)  # no label across a long suspension
    f["iid"], f["d"] = g.iid.values, g.d.values
    f["above50"], f["above200"] = (
        (c > s50).astype(float).where(s50.notna()),
        (c > s200).astype(float).where(s200.notna()),
    )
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
    m["vix_ch5"] = np.log(vix / vix.shift(5)).reindex(m.index)
    m["vix_pct250"] = vix.rolling(250, min_periods=100).rank(pct=True).reindex(m.index)
    gs = np.log(mk["NIFTY GS 10YR"].dropna())
    m["gsec_r20"] = (gs - gs.shift(20)).reindex(m.index)
    return m


def us_features(mk: pd.DataFrame, days: pd.DatetimeIndex) -> pd.DataFrame:
    """US closes of calendar day <= t (published before India's t+1 open), as-of joined onto Indian trading days."""
    u = pd.DataFrame(index=mk.index)
    for s, name in (("SP500", "sp"), ("NASDAQ", "nq")):
        x = np.log(mk[s].dropna())
        u[f"{name}_r1"], u[f"{name}_r5"], u[f"{name}_r20"] = (
            (x.diff()),
            (x - x.shift(5)),
            (x - x.shift(20)),
        )
        u[f"{name}_dsma200"] = mk[s].dropna() / mk[s].dropna().rolling(200).mean() - 1
    vx = mk["VIXUS"].dropna()
    u["vixus"], u["vixus_ch5"] = vx, np.log(vx / vx.shift(5))
    u = u.dropna(how="all")
    u.index.name = "d"
    out = pd.merge_asof(pd.DataFrame({"d": days}), u.reset_index(), on="d", direction="backward")
    return out.set_index("d")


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


def build_features() -> pd.DataFrame:
    with conn() as c:
        log("loading Kite daily bars (development window)")
        bars = load_bars(c)
        log(
            f"bars: {len(bars):,} rows, {bars.iid.nunique()} stocks, {bars.d.min().date()}..{bars.d.max().date()}"
        )
        mk = load_market(c)
    bars = clean(bars)
    mret = np.log(mk["NIFTY 500"].dropna()).diff()
    parts, breadth = [], []
    for i, (_, g) in enumerate(bars.groupby("iid", sort=False)):
        g = g.reset_index(drop=True)
        if len(g) < 60:
            continue
        f = stock_features(g, mret)
        breadth.append(f[["d", "above50", "above200", "newhi", "r1", "r20"]].copy())
        live = (
            (f.close >= MIN_PRICE)
            & (f.adv_raw >= MIN_ADV)
            & (f.nbars >= MIN_BARS)
            & (f.d >= pd.Timestamp("2017-01-01"))
        )
        f = f[live].drop(columns=["above50", "above200", "newhi"])
        parts.append(f.astype({k: "float32" for k in f.columns if k not in ("iid", "d")}))
        if i % 500 == 0:
            log(f"features: {i} stocks")
    feat = pd.concat(parts, ignore_index=True)
    del parts
    b = pd.concat(breadth)
    bd = b.groupby("d").agg(
        pct_above50=("above50", "mean"),
        pct_above200=("above200", "mean"),
        pct_newhi=("newhi", "mean"),
        pct_up1=("r1", lambda x: (x > 0).mean()),
        cs_med_r20=("r20", "median"),
        cs_disp_r20=("r20", lambda x: x.quantile(0.9) - x.quantile(0.1)),
    )
    bd["pct_up5"] = bd.pct_up1.rolling(5).mean()
    mf = market_features(mk).join(bd, how="outer")
    days = pd.DatetimeIndex(sorted(feat.d.unique()))
    mf = mf.reindex(days).join(us_features(mk, days))
    feat = feat.merge(mf.astype("float32"), left_on="d", right_index=True, how="left")
    for k in CS_RANK:
        feat[f"cs_{k}"] = feat.groupby("d")[k].rank(pct=True).astype("float32")
    for hz in HORIZONS:  # excess over the universe's median that day and its cross-sectional rank (the selection label)
        y = feat[f"y{hz}"]
        feat[f"x{hz}"] = (y - feat.groupby("d")[f"y{hz}"].transform("median")).astype("float32")
        feat[f"q{hz}"] = feat.groupby("d")[f"y{hz}"].rank(pct=True).astype("float32")
    log(
        f"feature table: {len(feat):,} rows x {feat.shape[1]} cols, {feat.iid.nunique()} stocks, {feat.d.nunique()} days"
    )
    feat.to_pickle(OUT / "features.pkl")
    mk.to_pickle(OUT / "market.pkl")
    return feat


NON_FEATURES = {"iid", "d", "adv_raw", "close", "nbars"} | {
    f"{p}{h}" for p in "yxq" for h in HORIZONS
}


def feature_cols(feat: pd.DataFrame) -> list[str]:
    return [k for k in feat.columns if k not in NON_FEATURES]


# ---------------------------------------------------------------- predictive power (out of sample, walk-forward)
def daily_ic(df: pd.DataFrame, score: str, target: str) -> pd.Series:
    """Spearman rank correlation of score vs target across stocks, one value per day."""
    x = df[["d", score, target]].dropna()
    rs = x.groupby("d")[score].rank()
    rt = x.groupby("d")[target].rank()
    t = pd.DataFrame({"d": x.d, "a": rs, "b": rt})
    return t.groupby("d").apply(lambda g: g.a.corr(g.b), include_groups=False)


def ic_summary(ic: pd.Series, hz: int) -> dict[str, float]:
    """Mean IC and a t-stat from non-overlapping days (every hz-th day), so overlapping labels do not inflate it."""
    ic = ic.dropna()
    sub = ic.iloc[::hz]
    return {
        "ic": float(ic.mean()),
        "t": float(sub.mean() / sub.std() * np.sqrt(len(sub))) if len(sub) > 2 else np.nan,
        "hit": float((ic > 0).mean()),
        "days": int(len(ic)),
    }


def walk_forward(feat: pd.DataFrame, hz: int, cols: list[str]) -> pd.DataFrame:
    import lightgbm as lgb

    days = np.array(sorted(feat.d.unique()))
    preds = []
    params = dict(
        objective="regression",
        learning_rate=0.03,
        num_leaves=31,
        min_data_in_leaf=5000,
        feature_fraction=0.6,
        bagging_fraction=0.5,
        bagging_freq=1,
        lambda_l2=10.0,
        verbose=-1,
        num_threads=12,
        seed=7,
    )
    for yr in TEST_YEARS:
        start = np.datetime64(f"{yr}-01-01")
        first_test = np.searchsorted(days, start)
        train_end = days[
            max(first_test - hz - 2, 0)
        ]  # purge: the last training label ends before the first test day
        tr = feat[(feat.d < train_end) & feat[f"q{hz}"].notna()]
        te = feat[(feat.d >= start) & (feat.d < np.datetime64(f"{yr + 1}-01-01"))]
        ds = lgb.Dataset(
            tr[cols].to_numpy(np.float32), tr[f"q{hz}"].to_numpy() - 0.5, free_raw_data=True
        )
        model = lgb.train(params, ds, num_boost_round=300)
        p = te[["iid", "d", f"y{hz}", f"x{hz}"]].copy()
        p["pred"] = model.predict(te[cols].to_numpy(np.float32), num_threads=12)
        preds.append(p)
        if yr == TEST_YEARS[-1]:
            imp = pd.Series(model.feature_importance("gain"), index=cols).sort_values(
                ascending=False
            )
            imp.to_csv(OUT / f"importance_h{hz}.csv")
        log(
            f"h={hz} test {yr}: train {len(tr):,} rows to {pd.Timestamp(train_end).date()}, test {len(te):,}"
        )
        del ds, tr
    return pd.concat(preds, ignore_index=True)


def load_feat() -> pd.DataFrame:
    feat = pd.read_pickle(OUT / "features.pkl")
    feat["age"] = np.log1p(np.minimum(feat.nbars, 500)).astype(
        "float32"
    )  # young-listing flag only: uncapped it encodes the calendar year
    return feat


def run_ic() -> None:
    feat = load_feat()
    cols = feature_cols(feat)
    stock_cols = [
        k
        for k in cols
        if not (k.startswith(("m_", "vix", "sp_", "nq_", "gsec", "pct_", "cs_med", "cs_disp")))
    ]
    test = feat[feat.d >= pd.Timestamp(f"{TEST_YEARS[0]}-01-01")]
    report: dict[str, object] = {
        "rows": len(feat),
        "stocks": int(feat.iid.nunique()),
        "features": cols,
    }
    # 1. each technical indicator alone: does a higher value today mean a higher h-day return than other stocks?
    single = []
    for hz in HORIZONS:
        for k in stock_cols:
            s = ic_summary(daily_ic(test, k, f"y{hz}"), hz)
            single.append({"h": hz, "feature": k, **s})
        log(f"single-feature ICs done for h={hz}")
    sf = pd.DataFrame(single)
    sf.to_csv(OUT / "single_feature_ic.csv", index=False)
    # 2. the trained model, out of sample, year by year
    model_rows = []
    for hz in HORIZONS:
        p = walk_forward(feat, hz, cols)
        p.to_pickle(OUT / f"preds_h{hz}.pkl")
        ic = daily_ic(p, "pred", f"y{hz}")
        s = ic_summary(ic, hz)
        by_year = {str(y): ic_summary(ic[ic.index.year == y], hz)["ic"] for y in TEST_YEARS}
        p["dec"] = p.groupby("d").pred.transform(
            lambda x: pd.qcut(x.rank(method="first"), 10, labels=False)
        )
        dec = p.groupby("dec")[f"y{hz}"].mean()
        model_rows.append(
            {
                "h": hz,
                **s,
                "by_year": by_year,
                "decile_mean_return": dec.round(5).tolist(),
                "top_minus_bottom": float(dec.iloc[-1] - dec.iloc[0]),
                "top_minus_all": float(dec.iloc[-1] - p[f"y{hz}"].mean()),
                "top_hit_up": float((p.loc[p.dec == 9, f"y{hz}"] > 0).mean()),
                "all_hit_up": float((p[f"y{hz}"] > 0).mean()),
            }
        )
        log(f"model h={hz}: {model_rows[-1]}")
    report["model"] = model_rows
    (OUT / "ic_report.json").write_text(json.dumps(report, indent=1, default=str))


# ---------------------------------------------------------------- portfolio backtest with the database's cost schedules
def load_prices(
    c: psycopg.Connection, iids: list[int], start: str
) -> tuple[pd.DataFrame, pd.DataFrame]:
    sql = (
        "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, close::float8"
        f" FROM bar_1d WHERE source='kite' AND ts >= '{start}' AND ts < '{END}' AND volume > 0 AND instrument_id = ANY(ARRAY[{','.join(map(str, iids))}]::bigint[])"
        " ORDER BY instrument_id, ts, dataset_version DESC"
    )
    df = copy_df(c, sql, ["iid", "d", "o", "c"])
    df["d"] = pd.to_datetime(df["d"])
    return df.pivot(index="d", columns="iid", values="o"), df.pivot(
        index="d", columns="iid", values="c"
    )


class Costs:
    """Exact per-order charges from the verified Zerodha DELIVERY schedules stored in cost_schedule, plus flat slippage."""

    def __init__(self, c: psycopg.Connection) -> None:
        from algo.backtest.costs import schedule_store

        self.book = schedule_store.load_book(c, "zerodha", ("verified",))
        self.used: set[str] = set()

    def order(self, day: pd.Timestamp, side: str, qty: int, price: float) -> float:
        from algo.backtest.costs.calculator import compute_charges

        sch = self.book.for_date(day.date(), "DELIVERY")
        self.used.add(f"{sch.id}@{sch.version}")
        return float(compute_charges(sch, side, Decimal(qty), Decimal(str(round(price, 2)))).total)


def simulate(
    sig: pd.DataFrame,
    opens: pd.DataFrame,
    closes: pd.DataFrame,
    costs: Costs,
    *,
    n: int,
    keep_pct: float,
    every: int,
    market_ok: pd.Series | None,
    capital: float = 2_000_000.0,
    confirm: int = 1,
) -> dict[str, object]:
    """Long-only, delivery. On every `every`-th signal day (after the close): rank stocks by score; SELL holdings that left the
    top `keep_pct` (or the liquid universe); BUY the best-ranked new names until `n` are held, each at equity/n.
    Orders fill at the next session's open +-5 bps. With `market_ok`, everything is sold and cash held while it is False.
    `confirm`: a holding is sold only after that many sell signals IN A ROW (checks where it ranks outside the top `keep_pct`
    or has left the universe); a check back inside resets its count to 0."""
    days = list(opens.index)
    pos = {k: i for i, k in enumerate(days)}
    sig_days = sorted(sig.d.unique())
    reb = set(sig_days[::every])
    by_day = {d: g for d, g in sig.groupby("d")}
    cash, hold, entry = capital, {}, {}
    strikes: dict[int, int] = {}
    eq, trades, charges_paid, turnover = [], [], 0.0, 0.0
    pending: tuple[list[int], list[int]] | None = None
    first, last = sig_days[0], sig_days[-1]
    for d in days[pos[first] : pos[last] + 2] if pos[last] + 1 < len(days) else days[pos[first] :]:
        if pending is not None:  # execute yesterday's decisions at today's open
            sells, buys = pending
            pending = None
            op = opens.loc[d]
            for iid in sells:
                px = op.get(iid)
                if px is None or np.isnan(px):
                    continue  # no session for this stock today: try again at the next decision
                fill = px * (1 - SLIP_BPS / 1e4)
                q = hold.pop(iid)
                strikes.pop(iid, None)
                fee = costs.order(d, "SELL", q, fill)
                cash += q * fill - fee
                charges_paid += fee
                turnover += q * fill
                e_px, e_d, e_fee = entry.pop(iid)
                trades.append(
                    {
                        "iid": iid,
                        "entry": e_d,
                        "exit": d,
                        "ret_net": (q * fill - fee) / (q * e_px + e_fee) - 1,
                    }
                )
            equity_now = cash + sum(
                q
                * (
                    op.get(i)
                    if not np.isnan(op.get(i, np.nan))
                    else closes[i].loc[:d].dropna().iloc[-1]
                )
                for i, q in hold.items()
            )
            for iid in buys:
                px = op.get(iid)
                if px is None or np.isnan(px) or len(hold) >= n:
                    continue
                fill = px * (1 + SLIP_BPS / 1e4)
                q = int(min(equity_now / n, cash * 0.999) // fill)
                if q <= 0:
                    continue
                fee = costs.order(d, "BUY", q, fill)
                cash -= q * fill + fee
                charges_paid += fee
                turnover += q * fill
                hold[iid] = q
                entry[iid] = (fill, d, fee)
        cl = closes.loc[d]
        value = cash + sum(
            q
            * (
                cl.get(i)
                if not np.isnan(cl.get(i, np.nan))
                else closes[i].loc[:d].dropna().iloc[-1]
            )
            for i, q in hold.items()
        )
        eq.append((d, value))
        if d in reb and d in by_day:
            g = by_day[d].dropna(subset=["score"])
            pct = g.score.rank(pct=True)
            rank = dict(zip(g.iid, pct, strict=True))
            if market_ok is not None and not bool(market_ok.get(d, True)):
                pending = (list(hold), [])
            else:
                for i in hold:
                    strikes[i] = strikes.get(i, 0) + 1 if rank.get(i, 0.0) < 1 - keep_pct else 0
                sells = [i for i in hold if strikes[i] >= confirm]
                room = n - (len(hold) - len(sells))
                cands = g.assign(p=pct.values).sort_values("score", ascending=False)
                buys = [i for i in cands.iid if i not in hold][: max(room, 0)]
                pending = (sells, buys)
    curve = pd.Series(dict(eq))
    return {
        "curve": curve,
        "trades": pd.DataFrame(trades),
        "charges": charges_paid,
        "turnover": turnover,
    }


def stats(curve: pd.Series) -> dict[str, float]:
    r = curve.pct_change().dropna()
    yrs = (curve.index[-1] - curve.index[0]).days / 365.25
    dd = (curve / curve.cummax() - 1).min()
    return {
        "cagr": float((curve.iloc[-1] / curve.iloc[0]) ** (1 / yrs) - 1),
        "vol": float(r.std() * np.sqrt(252)),
        "sharpe": float(r.mean() / r.std() * np.sqrt(252)),
        "max_dd": float(dd),
    }


def run_backtest() -> None:
    feat = load_feat()
    mk = pd.read_pickle(OUT / "market.pkl")
    start = f"{TEST_YEARS[0]}-01-01"
    test = feat[feat.d >= start]
    # a fixed, unfitted composite of the strongest single indicators (signs from economic priors, not tuned)
    comp = (
        test.groupby("d")["vol60"].rank(pct=True, ascending=False)
        + test.groupby("d")["hi52"].rank(pct=True)
        + test.groupby("d")["mom_12_1"].rank(pct=True)
        + test.groupby("d")["r5"].rank(pct=True, ascending=False)
    )
    composite = pd.DataFrame({"iid": test.iid, "d": test.d, "score": comp})
    n500 = mk["NIFTY 500"].dropna()
    market_ok = n500 > n500.rolling(200).mean()
    tri = mk["N500TRI"].dropna()
    with conn() as c:
        costs = Costs(c)
        opens, closes = load_prices(c, sorted(test.iid.unique().tolist()), start)
    log(f"prices: {opens.shape}")
    runs = []
    for hz in HORIZONS:
        p = pd.read_pickle(OUT / f"preds_h{hz}.pkl").rename(columns={"pred": "score"})[
            ["iid", "d", "score"]
        ]
        for flt in (False, True):
            runs.append((f"model_h{hz}" + ("_trend" if flt else ""), p, hz, flt))
    runs += [("composite_h20", composite, 20, False), ("composite_h20_trend", composite, 20, True)]
    rows, curves = [], {}
    for name, sig, every, flt in runs:
        res = simulate(
            sig,
            opens,
            closes,
            costs,
            n=20,
            keep_pct=0.25,
            every=every,
            market_ok=market_ok if flt else None,
        )
        cv = res["curve"]
        b = tri.reindex(cv.index).ffill()
        s, sb = stats(cv), stats(b)
        tr = res["trades"]
        yearly = {
            str(y): round(
                float(
                    cv[cv.index.year == y].iloc[-1] / cv[cv.index.year < y].iloc[-1] - 1
                    if y > TEST_YEARS[0]
                    else cv[cv.index.year == y].iloc[-1] / cv.iloc[0] - 1
                ),
                4,
            )
            for y in TEST_YEARS
        }
        yb = {
            str(y): round(
                float(
                    b[b.index.year == y].iloc[-1]
                    / (b[b.index.year < y].iloc[-1] if y > TEST_YEARS[0] else b.iloc[0])
                    - 1
                ),
                4,
            )
            for y in TEST_YEARS
        }
        row = {
            "run": name,
            **{k: round(v, 4) for k, v in s.items()},
            "n500tri_cagr": round(sb["cagr"], 4),
            "n500tri_sharpe": round(sb["sharpe"], 4),
            "n500tri_max_dd": round(sb["max_dd"], 4),
            "trades": len(tr),
            "win_rate": round(float((tr.ret_net > 0).mean()), 4) if len(tr) else None,
            "avg_trade_net": round(float(tr.ret_net.mean()), 4) if len(tr) else None,
            "avg_hold_days": round(float((tr.exit - tr.entry).dt.days.mean()), 1)
            if len(tr)
            else None,
            "charges_rs": round(res["charges"]),
            "charges_pct_of_start": round(res["charges"] / 2_000_000, 4),
            "turnover_x_per_year": round(
                res["turnover"] / cv.mean() / ((cv.index[-1] - cv.index[0]).days / 365.25), 2
            ),
            "yearly": yearly,
            "n500tri_yearly": yb,
        }
        rows.append(row)
        curves[name] = cv
        log(json.dumps(row, default=str))
    curves["N500TRI"] = tri.reindex(curves[runs[0][0]].index).ffill()
    pd.DataFrame(curves).to_csv(OUT / "equity_curves.csv")
    (OUT / "backtest_report.json").write_text(
        json.dumps(
            {
                "schedules_used": sorted(costs.used),
                "slippage_bps_per_side": SLIP_BPS,
                "capital": 2_000_000,
                "positions": 20,
                "runs": rows,
            },
            indent=1,
            default=str,
        )
    )


def run_baseline() -> None:
    """What the same universe and the same trading rules earn WITHOUT any signal: the bar the model must clear.
    (a) the equal-weight liquid universe, rebalanced daily, no costs; (b) random persistent scores (redrawn each quarter)
    through the exact simulator and costs, several seeds."""
    feat = load_feat()
    start = f"{TEST_YEARS[0]}-01-01"
    test = feat[feat.d >= start][["iid", "d", "close"]].copy()
    mk = pd.read_pickle(OUT / "market.pkl")
    tri = mk["N500TRI"].dropna()
    with conn() as c:
        costs = Costs(c)
        opens, closes = load_prices(c, sorted(test.iid.unique().tolist()), start)
    rets = closes.pct_change(fill_method=None)
    member = (
        test.assign(m=1.0).pivot(index="d", columns="iid", values="m").reindex(rets.index).shift(1)
    )  # in the universe at yesterday's close
    ew = (rets * member).sum(axis=1) / member.notna().sum(axis=1).replace(0, np.nan)
    ew_curve = (1 + ew.fillna(0)).cumprod()
    rows = [
        {
            "run": "equal_weight_universe_no_costs",
            **{k: round(v, 4) for k, v in stats(ew_curve).items()},
        }
    ]
    test["q"] = test.d.dt.to_period("Q")
    for seed in range(5):
        rng = np.random.default_rng(seed)
        keys = test[["iid", "q"]].drop_duplicates()
        keys["score"] = rng.random(len(keys))
        sig = test.merge(keys, on=["iid", "q"])[["iid", "d", "score"]]
        for every in (5, 20):
            res = simulate(
                sig, opens, closes, costs, n=20, keep_pct=0.25, every=every, market_ok=None
            )
            s = stats(res["curve"])
            rows.append(
                {
                    "run": f"random_seed{seed}_every{every}",
                    **{k: round(v, 4) for k, v in s.items()},
                    "trades": len(res["trades"]),
                }
            )
            log(rows[-1])
    rows.append(
        {
            "run": "N500TRI",
            **{k: round(v, 4) for k, v in stats(tri.reindex(ew_curve.index).ffill()).items()},
        }
    )
    (OUT / "baseline_report.json").write_text(json.dumps(rows, indent=1))


def run_hold() -> None:
    """Hold until 1, 2 or 3 sell signals in a row: does waiting for confirmation cut costs without losing the edge?
    Every combination is reported, and each one is also run with random scores (3 seeds) under the same rules."""
    feat = load_feat()
    start = f"{TEST_YEARS[0]}-01-01"
    test = feat[feat.d >= start]
    comp = (
        test.groupby("d")["vol60"].rank(pct=True, ascending=False)
        + test.groupby("d")["hi52"].rank(pct=True)
        + test.groupby("d")["mom_12_1"].rank(pct=True)
        + test.groupby("d")["r5"].rank(pct=True, ascending=False)
    )
    scores = {
        "model_h5": pd.read_pickle(OUT / "preds_h5.pkl").rename(columns={"pred": "score"})[
            ["iid", "d", "score"]
        ],
        "model_h20": pd.read_pickle(OUT / "preds_h20.pkl").rename(columns={"pred": "score"})[
            ["iid", "d", "score"]
        ],
        "composite": pd.DataFrame({"iid": test.iid, "d": test.d, "score": comp}),
    }
    base = test[["iid", "d"]].assign(q=test.d.dt.to_period("Q"))
    keys = base[["iid", "q"]].drop_duplicates()
    for seed in range(3):
        k = keys.assign(score=np.random.default_rng(seed).random(len(keys)))
        scores[f"random{seed}"] = base.merge(k, on=["iid", "q"])[["iid", "d", "score"]]
    tri = pd.read_pickle(OUT / "market.pkl")["N500TRI"].dropna()
    with conn() as c:
        costs = Costs(c)
        opens, closes = load_prices(c, sorted(test.iid.unique().tolist()), start)
    rows = []
    for every in (1, 5):
        for keep in (0.25, 0.5):
            for confirm in (1, 2, 3):
                for name, sig in scores.items():
                    res = simulate(
                        sig,
                        opens,
                        closes,
                        costs,
                        n=20,
                        keep_pct=keep,
                        every=every,
                        market_ok=None,
                        confirm=confirm,
                    )
                    cv, tr = res["curve"], res["trades"]
                    yrs = (cv.index[-1] - cv.index[0]).days / 365.25
                    rows.append({
                        "score": name, "check_every_days": every, "sell_below_top": keep, "confirm": confirm,
                        **{k2: round(v, 4) for k2, v in stats(cv).items()},
                        "trades_per_year": round(len(tr) / yrs, 1),
                        "avg_hold_days": round(float((tr.exit - tr.entry).dt.days.mean()), 1) if len(tr) else None,
                        "win_rate": round(float((tr.ret_net > 0).mean()), 4) if len(tr) else None,
                        "charges_pct_of_start": round(res["charges"] / 2_000_000, 4),
                        "turnover_x_per_year": round(res["turnover"] / cv.mean() / yrs, 2),
                    })  # fmt: skip
                    log(rows[-1])
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "hold_confirm_report.csv", index=False)
    log(f"N500TRI: {stats(tri.reindex(cv.index).ffill())}")


# ---------------------------------------------------------------- 3 PM sell decision (Kite minute bars)
# bar_1m ts is the bar's open in UTC; IST = UTC + 5:30. Bars opening before 09:30 UTC (15:00 IST) are known at 3 PM.
# The sell fills over 15:00-15:15 IST: the average close of the bars opening 09:30..09:44 UTC.
INTRADAY_SQL = """
SELECT instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date,
 (array_agg(open ORDER BY ts))[1]::float8,
 (max(high) FILTER (WHERE ts::time < '09:30'))::float8,
 (min(low) FILTER (WHERE ts::time < '09:30'))::float8,
 ((array_agg(close ORDER BY ts DESC) FILTER (WHERE ts::time < '09:30'))[1])::float8,
 ((array_agg(close ORDER BY ts DESC) FILTER (WHERE ts::time < '08:30'))[1])::float8,
 ((array_agg(close ORDER BY ts DESC) FILTER (WHERE ts::time < '04:45'))[1])::float8,
 (sum(volume) FILTER (WHERE ts::time < '09:30'))::float8,
 (sum(close * volume) FILTER (WHERE ts::time < '09:30') / NULLIF(sum(volume) FILTER (WHERE ts::time < '09:30'), 0))::float8,
 (avg(close) FILTER (WHERE ts::time >= '09:30' AND ts::time < '09:45'))::float8,
 (count(*) FILTER (WHERE ts::time < '09:30'))::int
FROM bar_1m WHERE source = 'kite' AND ts >= '{a}' AND ts < '{b}' GROUP BY 1, 2
"""
INTRADAY_COLS = [
    "iid",
    "d",
    "m_open",
    "h15",
    "l15",
    "p15",
    "p14",
    "p1015",
    "v15",
    "vwap15",
    "px_exec",
    "n15",
]


def build_intraday() -> None:
    parts = []
    with conn() as c:
        months = pd.date_range("2016-01-01", DEV_END, freq="MS")
        for a, b in zip(months[:-1], months[1:], strict=True):
            sql = INTRADAY_SQL.format(a=a.date(), b=min(b, pd.Timestamp(DEV_END)).date())
            assert b <= pd.Timestamp(DEV_END)  # never reads the holdout
            parts.append(copy_df(c, sql, INTRADAY_COLS))
            if a.month == 12:
                log(f"intraday through {a.date()}: {sum(len(p) for p in parts):,} stock-days")
    m = pd.concat(parts, ignore_index=True)
    m["d"] = pd.to_datetime(m["d"])
    m = m[
        (m.n15 >= 60) & m.px_exec.notna() & (m.p15 > 0)
    ]  # at least an hour of trading before 3 PM and a 3 PM print
    m.to_pickle(OUT / "intraday.pkl")
    log(f"intraday table: {len(m):,} stock-days, {m.iid.nunique()} stocks")


SELL_K = (5, 10)


def sell_dataset() -> pd.DataFrame:
    """One row per stock-day with minute data: yesterday's daily features (all known before the open) + today's intraday
    picture at 3 PM. Label: the return from selling at today's 3:00-3:15 price versus selling k sessions later at the same time."""
    m = pd.read_pickle(OUT / "intraday.pkl")
    feat = load_feat()
    cols = feature_cols(feat)
    daily = feat[["iid", "d", *cols, "close"]].copy()
    cal = np.array(sorted(set(feat.d.unique()) | set(m.d.unique())))
    nxt = pd.Series(
        np.append(cal[1:], np.datetime64("NaT")), index=cal
    )  # yesterday's features belong to the next session
    daily = (
        daily.assign(d=daily.d.map(nxt)).dropna(subset=["d"]).rename(columns={"close": "c_prev"})
    )
    with conn() as c:
        vol = copy_df(
            c,
            "SELECT DISTINCT ON (instrument_id, ts) instrument_id, (ts AT TIME ZONE 'Asia/Kolkata')::date, open::float8, volume::float8"
            f" FROM bar_1d WHERE source='kite' AND ts >= '2016-01-01' AND ts < '{DEV_END}' ORDER BY instrument_id, ts, dataset_version DESC",
            ["iid", "d", "o_day", "v"],
        )
    vol["d"] = pd.to_datetime(vol["d"])
    vol = vol.sort_values(["iid", "d"])
    vol["v20_prev"] = vol.groupby("iid").v.transform(lambda x: x.rolling(20).mean().shift(1))
    x = m.merge(daily, on=["iid", "d"], how="inner").merge(
        vol[["iid", "d", "o_day", "v20_prev"]], on=["iid", "d"], how="left"
    )
    x["i_ret_day"] = x.p15 / x.c_prev - 1
    x["i_ret_open"] = x.p15 / x.m_open - 1
    x["i_gap"] = x.o_day / x.c_prev - 1
    x["i_range"] = (x.h15 - x.l15) / x.m_open
    x["i_pos"] = ((x.p15 - x.l15) / (x.h15 - x.l15).replace(0, np.nan)).fillna(0.5)
    x["i_vwap"] = x.p15 / x.vwap15 - 1
    x["i_last_hour"] = x.p15 / x.p14 - 1
    x["i_first_hour"] = x.p1015 / x.m_open - 1
    x["i_from_high"] = x.p15 / x.h15 - 1
    x["i_vol"] = np.log(x.v15 / x.v20_prev)
    x["i_move_z"] = x.i_ret_day / x.vol20
    g = x.groupby("d")
    x["mi_ret_day"] = g.i_ret_day.transform("median")
    x["mi_up"] = g.i_ret_day.transform(lambda s: (s > 0).mean())
    x["mi_last_hour"] = g.i_last_hour.transform("median")
    x["mi_vwap"] = g.i_vwap.transform("median")
    x["i_rel_day"] = x.i_ret_day - x.mi_ret_day
    x["i_rel_last_hour"] = x.i_last_hour - x.mi_last_hour
    x = x.sort_values(["iid", "d"]).reset_index(drop=True)
    for k in SELL_K:
        later = x.groupby("iid").px_exec.shift(-k)
        span = (x.groupby("iid").d.shift(-k) - x.d).dt.days
        x[f"s{k}"] = (later / x.px_exec - 1).where(span <= k * 2 + 10)
        x[f"sr{k}"] = x[f"s{k}"] - x.groupby("d")[f"s{k}"].transform("median")
    return x


INTRA = [
    "i_ret_day", "i_ret_open", "i_gap", "i_range", "i_pos", "i_vwap", "i_last_hour", "i_first_hour", "i_from_high", "i_vol",
    "i_move_z", "mi_ret_day", "mi_up", "mi_last_hour", "mi_vwap", "i_rel_day", "i_rel_last_hour",
]  # fmt: skip


def run_sell_model() -> None:
    """Walk-forward: for test year Y the model is trained on everything before Y (purged). The 'strong sell' cut-off is the
    10% / 20% quantile of predictions that a model trained before Y-1 made on Y-1, so it is fixed before Y starts."""
    import lightgbm as lgb

    x = sell_dataset()
    feat_cols = (
        feature_cols(pd.read_pickle(OUT / "features.pkl").head(1)) + INTRA
    )  # ratios only: no raw prices, no fill price
    log(f"sell dataset: {len(x):,} rows, {x.iid.nunique()} stocks, {len(feat_cols)} features")
    params = dict(objective="huber", alpha=0.05, learning_rate=0.03, num_leaves=31, min_data_in_leaf=3000,
                  feature_fraction=0.6, bagging_fraction=0.5, bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=12, seed=7)  # fmt: skip
    days = np.array(sorted(x.d.unique()))

    def fit(target: str, end: np.datetime64, k: int) -> object:
        cut = days[max(np.searchsorted(days, end) - k - 2, 0)]
        tr = x[(x.d < cut) & x[target].notna()]
        y = tr[target].clip(-0.3, 0.3).to_numpy()
        return lgb.train(
            params, lgb.Dataset(tr[feat_cols].to_numpy(np.float32), y), num_boost_round=300
        )

    out, report = [], []
    for target, k in (("s10", 10), ("sr10", 10), ("s5", 5)):
        for yr in TEST_YEARS:
            y0, y1, yp = (
                np.datetime64(f"{yr}-01-01"),
                np.datetime64(f"{yr + 1}-01-01"),
                np.datetime64(f"{yr - 1}-01-01"),
            )
            calib = x[(x.d >= yp) & (x.d < y0)]
            mc = fit(target, yp, k)
            pc = mc.predict(calib[feat_cols].to_numpy(np.float32), num_threads=12)
            q10, q20 = np.quantile(pc, 0.10), np.quantile(pc, 0.20)
            mdl = fit(target, y0, k)
            te = x[(x.d >= y0) & (x.d < y1)]
            p = te[["iid", "d", "px_exec", "s5", "s10", "sr10"]].copy()
            p["sell_score"] = mdl.predict(te[feat_cols].to_numpy(np.float32), num_threads=12)
            p["strong10"], p["strong20"] = p.sell_score <= q10, p.sell_score <= q20
            p["target"], p["year"] = target, yr
            out.append(p)
            if yr == TEST_YEARS[-1]:
                imp = pd.Series(mdl.feature_importance("gain"), index=feat_cols)
                (imp / imp.sum()).sort_values(ascending=False).to_csv(
                    OUT / f"sell_importance_{target}.csv"
                )
        allp = pd.concat([o for o in out if o.target.iloc[0] == target])
        ic = daily_ic(allp, "sell_score", target)
        r = {"target": target, **ic_summary(ic, k)}
        for flag in ("strong10", "strong20"):
            s = allp[allp[flag]]
            r[f"{flag}_share"] = float(allp[flag].mean())
            r[f"{flag}_next10_mean"] = float(s.s10.mean())
            r[f"{flag}_next10_fell"] = float((s.s10 < 0).mean())
            r[f"{flag}_rel10_mean"] = float(s.sr10.mean())
        r["all_next10_mean"], r["all_next10_fell"] = (
            float(allp.s10.mean()),
            float((allp.s10 < 0).mean()),
        )
        report.append(r)
        log(json.dumps(r))
    pd.concat(out, ignore_index=True).to_pickle(OUT / "sell_preds.pkl")
    (OUT / "sell_model_report.json").write_text(
        json.dumps({"features": feat_cols, "rows": len(x), "results": report}, indent=1)
    )


def simulate_3pm(
    buy: pd.DataFrame,
    sell: pd.DataFrame | None,
    opens: pd.DataFrame,
    closes: pd.DataFrame,
    costs: Costs,
    *,
    n: int,
    confirm: int,
    capital: float = 2_000_000.0,
    rank_exit: float | None = None,
) -> dict[str, object]:
    """Each session: (1) BUYs decided after yesterday's close fill at today's open; (2) at 3 PM every holding with a sell
    reading for today gets one; after `confirm` strong readings in a row it is sold at the 3:00-3:15 average price;
    (3) close valuation; (4) free slots are filled from today's buy ranking (stocks with minute data today), filled tomorrow.
    `rank_exit` instead: the old rule, sell at the next open once the buy ranking drops the stock out of the top `rank_exit`."""
    days = list(opens.index)
    by_day = {d: g.sort_values("score", ascending=False) for d, g in buy.groupby("d")}
    sells = {} if sell is None else {(r.iid, r.d): (r.strong, r.px_exec) for r in sell.itertuples()}
    cash, hold, entry, strikes = capital, {}, {}, {}
    eq, trades = [], []
    acc = {"charges": 0.0, "turnover": 0.0}
    pend_buy: list[int] = []
    pend_sell: list[int] = []
    d0, d1 = min(by_day), max(by_day)

    def last_px(i: int, d: pd.Timestamp, row: pd.Series) -> float:
        v = row.get(i, np.nan)
        return v if not np.isnan(v) else closes[i].loc[:d].dropna().iloc[-1]

    def do_sell(i: int, d: pd.Timestamp, px: float) -> float:
        fill = px * (1 - SLIP_BPS / 1e4)
        q = hold.pop(i)
        strikes.pop(i, None)
        fee = costs.order(d, "SELL", q, fill)
        acc["charges"] += fee
        acc["turnover"] += q * fill
        e_px, e_d, e_fee = entry.pop(i)
        trades.append(
            {
                "iid": i,
                "entry": e_d,
                "exit": d,
                "ret_net": (q * fill - fee) / (q * e_px + e_fee) - 1,
            }
        )
        return q * fill - fee

    for d in [x for x in days if d0 <= x]:
        op = opens.loc[d]
        for i in pend_sell:
            if i in hold and not np.isnan(op.get(i, np.nan)):
                cash += do_sell(i, d, op[i])
        pend_sell = []
        if pend_buy:
            eq_now = cash + sum(q * last_px(i, d, op) for i, q in hold.items())
            for i in pend_buy:
                px = op.get(i, np.nan)
                if np.isnan(px) or len(hold) >= n or i in hold:
                    continue
                fill = px * (1 + SLIP_BPS / 1e4)
                q = int(min(eq_now / n, cash * 0.999) // fill)
                if q <= 0:
                    continue
                fee = costs.order(d, "BUY", q, fill)
                cash -= q * fill + fee
                acc["charges"] += fee
                acc["turnover"] += q * fill
                hold[i], entry[i] = q, (fill, d, fee)
            pend_buy = []
        if sell is not None:  # 3 PM decision
            for i in list(hold):
                s = sells.get((i, d))
                if s is None:
                    continue
                strikes[i] = strikes.get(i, 0) + 1 if s[0] else 0
                if strikes[i] >= confirm and entry[i][1] < d:  # never sell on the day it was bought
                    cash += do_sell(i, d, s[1])
        cl = closes.loc[d]
        eq.append((d, cash + sum(q * last_px(i, d, cl) for i, q in hold.items())))
        if d >= d1:
            break
        g = by_day.get(d)
        if g is None:
            continue
        if rank_exit is not None:
            pct = dict(zip(g.iid, g.score.rank(pct=True), strict=True))
            pend_sell = [i for i in hold if pct.get(i, 0.0) < 1 - rank_exit]
        room = n - len(hold) + len(pend_sell)
        pend_buy = [i for i in g.iid if i not in hold][: max(room, 0)]
    return {"curve": pd.Series(dict(eq)), "trades": pd.DataFrame(trades), **acc}


def run_3pm_backtest() -> None:
    sp = pd.read_pickle(OUT / "sell_preds.pkl")
    covered = sp[["iid", "d"]].drop_duplicates()
    buy = pd.read_pickle(OUT / "preds_h20.pkl").rename(columns={"pred": "score"})[
        ["iid", "d", "score"]
    ]
    buy = buy.merge(covered, on=["iid", "d"])  # buy only what the 3 PM model can watch
    start = f"{TEST_YEARS[0]}-01-01"
    with conn() as c:
        costs = Costs(c)
        opens, closes = load_prices(c, sorted(buy.iid.unique().tolist()), start)
    tri = pd.read_pickle(OUT / "market.pkl")["N500TRI"].dropna()
    look = sp[sp.target == "s10"][["iid", "d", "s10"]]
    rows = []

    def record(name: str, res: dict[str, object]) -> None:
        cv, tr = res["curve"], res["trades"]
        yrs = (cv.index[-1] - cv.index[0]).days / 365.25
        r = {"run": name, **{k: round(v, 4) for k, v in stats(cv).items()}, "trades_per_year": round(len(tr) / yrs, 1),
             "avg_hold_days": round(float((tr.exit - tr.entry).dt.days.mean()), 1), "win_rate": round(float((tr.ret_net > 0).mean()), 4),
             "charges_pct_of_start": round(res["charges"] / 2_000_000, 4)}  # fmt: skip
        a = tr.merge(look, left_on=["iid", "exit"], right_on=["iid", "d"], how="left")
        r["after_sell_next10_mean"] = round(
            float(a.s10.mean()), 4
        )  # what the stock did in the 10 sessions after we sold
        r["after_sell_next10_fell"] = round(float((a.s10 < 0).mean()), 4)
        rows.append(r)
        log(json.dumps(r))

    record(
        "old_rule_rank_exit_top25",
        simulate_3pm(buy, None, opens, closes, costs, n=20, confirm=1, rank_exit=0.25),
    )
    for target in ("s10", "sr10", "s5"):
        t = sp[sp.target == target]
        for flag in ("strong10", "strong20"):
            for confirm in (1, 2):
                sig = t[["iid", "d", "px_exec"]].assign(strong=t[flag].values)
                record(
                    f"3pm_{target}_{flag}_confirm{confirm}",
                    simulate_3pm(buy, sig, opens, closes, costs, n=20, confirm=confirm),
                )
    t = sp[sp.target == "s10"]
    for share in (
        0.10,
        0.20,
    ):  # random 3 PM sells at the same rate: does the model's timing beat chance?
        for confirm in (1, 2):
            for seed in range(3):
                rnd = np.random.default_rng(seed).random(len(t)) < share
                sig = t[["iid", "d", "px_exec"]].assign(strong=rnd)
                res = simulate_3pm(buy, sig, opens, closes, costs, n=20, confirm=confirm)
                record(f"random_sell_{int(share * 100)}pct_confirm{confirm}_seed{seed}", res)
    rows.append(
        {
            "run": "N500TRI",
            **{k: round(v, 4) for k, v in stats(tri.reindex(res["curve"].index).ffill()).items()},
        }
    )
    pd.DataFrame(rows).to_csv(OUT / "sell_3pm_backtest.csv", index=False)


# ---------------------------------------------------------------- frozen final test on the holdout, then today's signals
FREEZE = ROOT / "data" / "research" / "fresh_technical" / "holdout_freeze.json"
FROZEN_RULE = {
    "candidate": "fresh_technical_h20_rank_confirm2",
    "model": "LightGBM regression on the 20-session cross-sectional rank of the open-to-open return (q20 - 0.5); params "
    "objective=regression lr=0.03 leaves=31 min_data_in_leaf=5000 feature_fraction=0.6 bagging=0.5/1 l2=10 seed=7, 300 rounds",
    "features": "feature_cols() of build_features(): 100 technical stock, market, breadth and US features",
    "universe": "close >= Rs 20, median 20-day traded value >= Rs 5 crore, >= 200 bars; ETFs excluded; Kite daily bars only",
    "buy": "after each close, buy the highest-scored stocks not held until 20 are held, each at equity/20; fill next open +5 bps",
    "sell": "sell signal = outside the top 25% of that close's ranking (or out of the universe); "
    "sell at the next open after 2 signals in a row; a close back inside resets the count",
    "primary": {"n": 20, "keep_pct": 0.25, "every": 1, "confirm": 2},
    "secondary_reported_not_decisive": [
        {"confirm": 1},
        {"confirm": 3},
        "random scores x5 under the primary rule",
    ],
    "costs": "verified zerodha DELIVERY schedules from cost_schedule via compute_charges + 5 bps slippage per side",
    "training_for_test": "all rows before 2025-01-01, purged 22 sessions",
    "holdout": [DEV_END, HOLDOUT_END],
    "dev_result_2019_2024": {"cagr": 0.429, "sharpe": 1.915, "max_dd": -0.349},
}
LGB_PARAMS = dict(
    objective="regression", learning_rate=0.03, num_leaves=31, min_data_in_leaf=5000, feature_fraction=0.6,
    bagging_fraction=0.5, bagging_freq=1, lambda_l2=10.0, verbose=-1, num_threads=12, seed=7,
)  # fmt: skip


def _script_hash() -> str:
    import hashlib

    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def run_freeze() -> None:
    if FREEZE.exists():
        raise SystemExit(f"already frozen: {FREEZE}")
    from datetime import UTC, datetime

    rec = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "script_sha256": _script_hash(),
        "rule": FROZEN_RULE,
    }
    FREEZE.write_text(json.dumps(rec, indent=1))
    log(f"frozen: {FREEZE}")


def _sim_row(name: str, res: dict[str, object], tri: pd.Series) -> dict[str, object]:
    cv, tr = res["curve"], res["trades"]
    yrs = (cv.index[-1] - cv.index[0]).days / 365.25
    b = tri.reindex(cv.index).ffill()
    yearly = {}
    for y in sorted(set(cv.index.year)):
        prev = cv[cv.index.year < y]
        yearly[str(y)] = round(
            float(
                cv[cv.index.year == y].iloc[-1] / (prev.iloc[-1] if len(prev) else cv.iloc[0]) - 1
            ),
            4,
        )
    return {
        "run": name, **{k: round(v, 4) for k, v in stats(cv).items()}, "from": str(cv.index[0].date()), "to": str(cv.index[-1].date()),
        "n500tri": {k: round(v, 4) for k, v in stats(b).items()}, "yearly": yearly,
        "trades": len(tr), "trades_per_year": round(len(tr) / yrs, 1),
        "avg_hold_days": round(float((tr.exit - tr.entry).dt.days.mean()), 1) if len(tr) else None,
        "win_rate": round(float((tr.ret_net > 0).mean()), 4) if len(tr) else None,
        "charges_rs": round(res["charges"]),
    }  # fmt: skip


def run_final() -> None:
    import lightgbm as lgb

    rec = json.loads(FREEZE.read_text())
    if rec["script_sha256"] != _script_hash():
        raise SystemExit(
            "the script changed after the freeze: the frozen candidate is not what would run"
        )
    assert END > HOLDOUT_END, "set STUDY_END past the holdout end"
    feat = load_feat()
    cols = feature_cols(feat)
    days = np.array(sorted(feat.d.unique()))
    h0, h1 = np.datetime64(DEV_END), np.datetime64(HOLDOUT_END)
    # 1. the frozen model, trained only on data before the holdout, scores the holdout
    train_end = days[np.searchsorted(days, h0) - 22]
    tr = feat[(feat.d < train_end) & feat.q20.notna()]
    model = lgb.train(
        LGB_PARAMS,
        lgb.Dataset(tr[cols].to_numpy(np.float32), tr.q20.to_numpy() - 0.5),
        num_boost_round=300,
    )
    te = feat[(feat.d >= h0) & (feat.d <= h1)]
    p = te[["iid", "d", "y20"]].copy()
    p["score"] = model.predict(te[cols].to_numpy(np.float32), num_threads=12)
    p.to_pickle(OUT / "holdout_preds.pkl")
    log(
        f"holdout scored: {len(p):,} rows, {p.d.nunique()} days, trained on {len(tr):,} rows to {pd.Timestamp(train_end).date()}"
    )
    last_label = days[
        np.searchsorted(days, h1, side="right") - 1 - 21
    ]  # labels that end inside the holdout
    q = p[p.d <= last_label]
    ic = daily_ic(q, "score", "y20")
    qq = q.assign(
        dec=q.groupby("d").score.transform(
            lambda x: pd.qcut(x.rank(method="first"), 10, labels=False)
        )
    )
    dec = qq.groupby("dec").y20.mean()
    signal = {**ic_summary(ic, 20), "by_year": {str(y): float(ic[ic.index.year == y].mean()) for y in (2025, 2026)},
              "decile_mean_20d": dec.round(4).tolist(), "top_minus_all": float(dec.iloc[-1] - q.y20.mean()),
              "top_hit_up": float((qq[qq.dec == 9].y20 > 0).mean()), "all_hit_up": float((q.y20 > 0).mean()),
              "label_days_to": str(pd.Timestamp(last_label).date())}  # fmt: skip
    log(json.dumps(signal))
    # 2. the frozen trading rule, exact costs
    mk = pd.read_pickle(OUT / "market.pkl")
    tri = mk["N500TRI"].dropna()
    with conn() as c:
        costs = Costs(c)
        opens, closes = load_prices(c, sorted(p.iid.unique().tolist()), DEV_END)
    sig = p[["iid", "d", "score"]]
    pr = FROZEN_RULE["primary"]
    runs = []
    for confirm in (2, 1, 3):
        res = simulate(
            sig,
            opens,
            closes,
            costs,
            n=pr["n"],
            keep_pct=pr["keep_pct"],
            every=pr["every"],
            market_ok=None,
            confirm=confirm,
        )
        runs.append(
            _sim_row(
                f"confirm{confirm}" + (" (PRIMARY)" if confirm == pr["confirm"] else ""), res, tri
            )
        )
        log(json.dumps(runs[-1]))
    base = p[["iid", "d"]].assign(q=p.d.dt.to_period("Q"))
    keys = base[["iid", "q"]].drop_duplicates()
    for seed in range(5):
        k = keys.assign(score=np.random.default_rng(seed).random(len(keys)))
        rs = base.merge(k, on=["iid", "q"])[["iid", "d", "score"]]
        res = simulate(
            rs, opens, closes, costs, n=20, keep_pct=0.25, every=1, market_ok=None, confirm=2
        )
        runs.append(_sim_row(f"random_seed{seed}_confirm2", res, tri))
        log(json.dumps(runs[-1]))
    out = {
        "freeze": rec,
        "signal_quality": signal,
        "schedules_used": sorted(costs.used),
        "runs": runs,
    }
    (OUT / "holdout_result.json").write_text(json.dumps(out, indent=1, default=str))
    # 3. the same model trained on everything with a label, scoring the latest sessions: today's signals
    full = feat[feat.q20.notna()]
    model = lgb.train(
        LGB_PARAMS,
        lgb.Dataset(full[cols].to_numpy(np.float32), full.q20.to_numpy() - 0.5),
        num_boost_round=300,
    )
    recent_days = days[-10:]
    r = feat[feat.d.isin(recent_days)][["iid", "d", "close", *cols]].copy()
    r["score"] = model.predict(r[cols].to_numpy(np.float32), num_threads=12)
    r["rank_pct"] = r.groupby("d").score.rank(pct=True)
    r["sell_signal"] = r.rank_pct < 1 - pr["keep_pct"]
    wide = r.pivot(index="d", columns="iid", values="sell_signal").reindex(recent_days)
    run = {}
    for i in wide.columns:  # consecutive sell signals ending on the latest close (out of the universe counts as a signal)
        s, cnt = wide[i].to_numpy(), 0
        for v in s[::-1]:
            if v is True or v != v or v is None:
                cnt += 1
            else:
                break
        run[i] = cnt
    last = r[r.d == recent_days[-1]].copy()
    last["sell_signals_in_a_row"] = last.iid.map(run)
    last = last.sort_values("score", ascending=False).reset_index(drop=True)
    last["position"] = np.arange(1, len(last) + 1)
    last["action_if_not_held"] = np.where(last.position <= pr["n"], "BUY (top 20)", "-")
    last["action_if_held"] = np.select(
        [last.sell_signals_in_a_row >= pr["confirm"], last.sell_signals_in_a_row == 1],
        ["SELL", "WATCH (1 sell signal)"],
        "HOLD",
    )
    with conn() as c:
        names = dict(c.execute("SELECT instrument_id, symbol FROM instrument").fetchall())
    last.insert(0, "symbol", last.iid.map(names))
    fn = OUT / f"signals_{pd.Timestamp(recent_days[-1]).date()}.csv"
    last[
        [
            "symbol",
            "iid",
            "close",
            "score",
            "rank_pct",
            "position",
            "sell_signals_in_a_row",
            "action_if_not_held",
            "action_if_held",
        ]
    ].to_csv(fn, index=False)
    log(f"signals for the close of {pd.Timestamp(recent_days[-1]).date()}: {fn}")


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "features"
    with conn() as lock:
        lock.autocommit = True
        with slot.hold(lock, "study_fresh_technical"):
            if step == "freeze":
                run_freeze()
            if step == "final":
                run_final()
            if step == "bt3pm":
                run_3pm_backtest()
            if step == "intraday":
                build_intraday()
            if step == "sellmodel":
                run_sell_model()
            if step == "hold":
                run_hold()
            if step == "baseline":
                run_baseline()
            if step in ("features", "all"):
                build_features()
            if step in ("ic", "all"):
                run_ic()
            if step in ("backtest", "all"):
                run_backtest()
