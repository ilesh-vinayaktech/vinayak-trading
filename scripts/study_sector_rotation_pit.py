# ruff: noqa: E501
"""Industry rotation, re-tested with POINT-IN-TIME membership (2026-11-23). RESEARCH ONLY. FROZEN BEFORE THE FIRST RUN.
DEV DATA ONLY: signal days from 2018-12-14 to 2022-03-31, so the 2025-26 holdout is not read (the window ends where our monthly Nifty 200 archive ends).
Why: `study_sector_rotation.py` took today's Nifty 500 list and today's industries and applied them to the past, which flatters any sector idea (stocks that left the index are absent; a stock's industry is today's). It failed its frozen rule on the
primary (industry rank IC t 1.39) but its 126-session variant was a lead. This re-test removes the survivorship part and measures how much it mattered.
  PIT      universe = the Nifty 200 constituents at the latest monthly snapshot on or before each signal day (`index_monthly_constituent`, the NSE archive), liquid (20-session median traded value >= Rs 5 crore, as before).
  CONTROL  the original universe in the SAME window: today's Nifty 500 list, liquid. The two differ only in who is in the universe each month.
Groups (both runs): the 20 NSE industry groups. A stock's group is today's (`instrument_sector`) where it is in today's list, else its latest archive label mapped by OLD_LABELS, else it is left out and counted. Today's group for the survivors stays a hindsight element
(large companies rarely change industry); the 'CONSUMER GOODS' label is ambiguous (staples vs durables) and is mapped to staples: both are stated limits, not fixed here.
Same rules as the original: signal at close t, entry at the close of t+1, exit at the next month's t+1, median stock return per group over L sessions (L = 21, 63, 126), 0.40% round trip on every name replaced, 2000 random K-industry draws, K = 3, groups of >= 8 stocks.
  PRIMARY (unchanged): L = 63, top 3 industries.
FROZEN READING (applied to the PIT run alone, all four): industry rank IC > 0 with t >= 2; top-K net monthly excess > 0 and above the 95th percentile of the random draws; net excess positive in each of the full years 2019, 2020 and 2021;
top-K beats bottom-K. Anything else is FAIL. A sensitivity L that passes while the primary fails is a lead only. The CONTROL is reported beside it and has NO verdict: the difference between the two is the size of the survivorship bias.
DIAGNOSTIC ADDED AFTER THE FIRST RUN (it changes no rule): the CONTROL above differs from PIT in two ways (survivors only, AND a wider universe: today's Nifty 500 against the Nifty 200 of the day), so its gap is not purely survivorship. SURVIVORS is the PIT universe
restricted to stocks still in today's list: the same members each month as PIT minus the ones that later left, so PIT minus SURVIVORS is survivorship alone.
This window has about 40 months (the original had 61), so it has less power: a FAIL here is weak evidence against the idea, a PASS is weak evidence for it.
usage: study_sector_rotation_pit.py [--db URL] [--draws 2000] | --selftest"""

import argparse
import bisect
import os
import sys
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study_common as sc
import study_sector_rotation as sr

FROM, LAST = date(2018, 6, 1), date(2022, 3, 31)
FIRST_SIGNAL, LAST_SIGNAL = np.datetime64("2018-12-14"), np.datetime64("2022-03-31")
FULL_YEARS = (2019, 2020, 2021)
# Archive labels (old and new NSE taxonomy) of stocks no longer in today's list -> today's 20 groups. Unlisted labels are left out.
OLD_LABELS = {
    "FINANCIAL SERVICES": "Financial Services", "Financial Services": "Financial Services", "FINANCE": "Financial Services", "FINANCE - HOUSING": "Financial Services", "FINANCIAL INSTITUTION": "Financial Services", "BANKS": "Financial Services",
    "CONSUMER GOODS": "Fast Moving Consumer Goods", "PERSONAL CARE": "Fast Moving Consumer Goods", "FOOD AND FOOD PROCESSING": "Fast Moving Consumer Goods", "Fast Moving Consumer Goods": "Fast Moving Consumer Goods", "BREW/DISTILLERIES": "Fast Moving Consumer Goods", "CIGARETTES": "Fast Moving Consumer Goods", "TEA AND COFFEE": "Fast Moving Consumer Goods",
    "PHARMA": "Healthcare", "PHARMACEUTICALS": "Healthcare", "Healthcare": "Healthcare", "HEALTHCARE SERVICES": "Healthcare",
    "IT": "Information Technology", "COMPUTERS - SOFTWARE": "Information Technology", "Information Technology": "Information Technology",
    "MEDIA & ENTERTAINMENT": "Media Entertainment & Publication", "MEDIA, PUBLICATION ENTERTAINMENT &": "Media Entertainment & Publication", "Media, Entertainment & Publication": "Media Entertainment & Publication",
    "AUTOMOBILE": "Automobile and Auto Components", "AUTO ANCILLARIES": "Automobile and Auto Components", "TYRES": "Automobile and Auto Components", "AUTOMOBILES - 4 WHEELERS": "Automobile and Auto Components", "AUTOMOBILES - 2 AND 3 WHEELERS": "Automobile and Auto Components", "Automobile and Auto Components": "Automobile and Auto Components",
    "SERVICES": "Services", "Services": "Services", "TRAVEL AND TRANSPORT": "Services", "SHIPPING": "Services",
    "CONSUMER SERVICES": "Consumer Services", "Consumer Services": "Consumer Services", "HOTELS": "Consumer Services",
    "CONSTRUCTION": "Construction", "Construction": "Construction", "INDUSTRIAL MANUFACTURING": "Capital Goods", "Capital Goods": "Capital Goods", "ELECTRICAL EQUIPMENT": "Capital Goods", "ENGINEERING": "Capital Goods", "CASTINGS/FORGINGS": "Capital Goods",
    "ENERGY": "Oil Gas & Consumable Fuels", "OIL & GAS": "Oil Gas & Consumable Fuels", "GAS": "Oil Gas & Consumable Fuels", "REFINERIES": "Oil Gas & Consumable Fuels", "OIL EXPLORATION/PRODUCTION": "Oil Gas & Consumable Fuels", "Oil, Gas & Consumable Fuels": "Oil Gas & Consumable Fuels", "PETROCHEMICALS": "Oil Gas & Consumable Fuels",
    "POWER": "Power", "Power": "Power",
    "GEMS JEWELLERY AND WATCHES": "Consumer Durables", "CONSUMER DURABLES": "Consumer Durables", "Consumer Durables": "Consumer Durables",
    "CHEMICALS": "Chemicals", "Chemicals": "Chemicals", "CHEMICALS - ORGANIC": "Chemicals", "CHEMICALS - INORGANIC": "Chemicals", "CHEMICALS - SPECIALITY": "Chemicals", "FERTILISERS & PESTICIDES": "Chemicals", "FERTILISERS": "Chemicals", "PESTICIDES AND AGROCHEMICALS": "Chemicals", "PAINTS": "Chemicals",
    "TELECOM": "Telecommunication", "TELECOMMUNICATION - SERVICES": "Telecommunication", "Telecommunication": "Telecommunication", "TELECOMMUNICATION - EQUIPMENT": "Telecommunication",
    "TEXTILES": "Textiles", "TEXTILE PRODUCTS": "Textiles", "Textiles": "Textiles", "TEXTILES - SYNTHETIC": "Textiles",
    "METALS": "Metals & Mining", "Metals & Mining": "Metals & Mining", "STEEL AND STEEL PRODUCTS": "Metals & Mining", "ALUMINIUM": "Metals & Mining", "MINING": "Metals & Mining",
    "CEMENT & CEMENT PRODUCTS": "Construction Materials", "CEMENT AND CEMENT PRODUCTS": "Construction Materials", "Construction Materials": "Construction Materials",
    "Realty": "Realty", "DIVERSIFIED": "Diversified",
}  # fmt: skip


def allowed_factory(members: dict[date, set[int]]):  # type: ignore[no-untyped-def]
    """`allowed(day)`: the members at the latest snapshot on or before `day` (nobody before the first snapshot)."""
    days = sorted(members)

    def allowed(day) -> set[int]:  # type: ignore[no-untyped-def]
        d = day.astype("datetime64[D]").astype(object)
        i = bisect.bisect_right(days, d) - 1
        return members[days[i]] if i >= 0 else set()

    return allowed


def group_map(current: dict[int, str], labels: dict[int, str]) -> dict[int, str]:
    """Today's group where the stock is in today's list, else its latest archive label mapped, else none."""
    out = dict(current)
    for iid, label in labels.items():
        if iid not in out and label in OLD_LABELS:
            out[iid] = OLD_LABELS[label]
    return out


def verdict_pit(r: dict[str, object]) -> tuple[bool, list[str]]:
    yrs = r["years"]  # type: ignore[assignment]
    checks = {
        "industry IC > 0, t >= 2": r["ic_ind"] > 0 and r["ic_ind_t"] >= 2,  # type: ignore[operator]
        "top-K net excess > 0 and above random p95": r["top_net"] > 0 and r["pctile"] >= 95,  # type: ignore[operator]
        "net excess > 0 in each of 2019, 2020, 2021": all(yrs.get(y, -1) > 0 for y in FULL_YEARS),  # type: ignore[attr-defined]
        "top-K beats bottom-K": r["top_net"] > r["bot_net"],  # type: ignore[operator]
    }
    return all(checks.values()), [f"{'ok  ' if v else 'FAIL'} {k}" for k, v in checks.items()]


def selftest() -> None:
    m = {date(2020, 1, 31): {1, 2}, date(2020, 3, 31): {2, 3}}
    al = allowed_factory(m)
    assert (
        al(np.datetime64("2019-12-31")) == set()
        and al(np.datetime64("2020-02-15")) == {1, 2}
        and al(np.datetime64("2020-03-31")) == {2, 3}
        and al(np.datetime64("2021-01-01")) == {2, 3}
    )
    g = group_map({1: "Realty"}, {1: "BANKS", 2: "PHARMA", 3: "NO SUCH LABEL"})
    assert g == {
        1: "Realty",
        2: "Healthcare",
    }  # today's group wins; an unknown label leaves the stock out
    good = sr.evaluate(sr.fake(0.8), 3, 200)
    assert not verdict_pit({**good, "years": {2019: 0.01, 2020: 0.01}})[
        0
    ]  # a missing year is not a pass
    print("selftest ok: point-in-time membership, group mapping and the frozen reading behave")


def main(db: str, draws: int) -> None:
    import psycopg

    from algo.data import sectors as sd
    from algo.market import rise_odds as ro

    with psycopg.connect(db) as conn:
        sc.use_kite_panel(ro)
        p = ro.load_panel(conn, FROM, LAST)
        current = sd.sectors_on(conn, date(2026, 11, 23))
        rows = conn.execute(
            "SELECT s.as_of, c.instrument_id FROM index_monthly_snapshot s JOIN index_monthly_constituent c USING (snapshot_id)"
            " WHERE s.component='NIFTY_200' AND c.instrument_id IS NOT NULL AND s.as_of <= %s",
            (LAST,),
        ).fetchall()
        labels = dict(
            conn.execute(
                "SELECT DISTINCT ON (c.instrument_id) c.instrument_id, c.industry FROM index_monthly_snapshot s JOIN index_monthly_constituent c USING (snapshot_id)"
                " WHERE s.component='NIFTY_200' AND c.instrument_id IS NOT NULL AND s.as_of <= %s ORDER BY c.instrument_id, s.as_of DESC",
                (LAST,),
            ).fetchall()
        )
    members: dict[date, set[int]] = {}
    for as_of, iid in rows:
        members.setdefault(as_of, set()).add(int(iid))
    ever = set().union(*members.values())
    groups = group_map(current, {int(i): str(lab) for i, lab in labels.items()})
    exited = [i for i in ever if i not in current]
    print(
        f"panel {p.close.shape}; {len(members)} monthly Nifty 200 snapshots {min(members)} to {max(members)}; {len(ever)} stocks ever in it, {len(exited)} of them not in today's list ({sum(1 for i in exited if i in groups)} mapped to a group, {sum(1 for i in exited if i not in groups)} left out)\n"
    )
    allowed = allowed_factory(members)
    for look in sr.LOOKS:
        pit = sr.build_months(
            p, groups, look, allowed=allowed, first=FIRST_SIGNAL, last=LAST_SIGNAL
        )
        ctl = sr.build_months(p, dict(current), look, first=FIRST_SIGNAL, last=LAST_SIGNAL)
        surv = sr.build_months(
            p,
            groups,
            look,
            allowed=lambda day: allowed(day) & set(current),
            first=FIRST_SIGNAL,
            last=LAST_SIGNAL,
        )
        rp, rc, rs = (
            sr.evaluate(pit, sr.K, draws),
            sr.evaluate(ctl, sr.K, draws),
            sr.evaluate(surv, sr.K, draws),
        )
        tag = "PRIMARY" if look == sr.PRIMARY else "sensitivity"
        print(f"--- L={look} sessions ({tag}), top {sr.K} industries")
        for name, r, ms in (
            ("PIT      ", rp, pit),
            ("SURVIVORS", rs, surv),
            ("CONTROL  ", rc, ctl),
        ):
            size = float(np.mean([len(m.fwd) for m in ms]))
            print(
                f"  {name} {r['n']} months, ~{size:.0f} stocks a month: industry IC {r['ic_ind']:+.3f} (t {r['ic_ind_t']:+.2f}); top-K net {100 * r['top_net']:+.2f}%/month (t {r['top_net_t']:+.2f}), bottom-K {100 * r['bot_net']:+.2f}%, random median {100 * r['rand_median']:+.2f}%, percentile {r['pctile']:.0f} (gross vs gross {r['pctile_gross']:.0f})"
            )  # type: ignore[str-format]
            print(
                "          by year: "
                + ", ".join(f"{y} {100 * v:+.2f}%" for y, v in r["years"].items())
            )  # type: ignore[attr-defined]
        print(
            f"  survivorship bias (CONTROL minus PIT): top-K net {100 * (rc['top_net'] - rp['top_net']):+.2f} points a month, industry IC {rc['ic_ind'] - rp['ic_ind']:+.3f}"
        )  # type: ignore[operator]
        if look == sr.PRIMARY:
            ok, lines = verdict_pit(rp)
            print(
                "  "
                + "\n  ".join(lines)
                + f"\n  VERDICT (frozen rule, PIT run): {'PASS' if ok else 'FAIL'}"
            )
        print()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL", ""))
    ap.add_argument("--draws", type=int, default=2000)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    selftest() if a.selftest else main(a.db, a.draws)
