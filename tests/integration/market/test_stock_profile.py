"""One stock's risk profile and the cost of a trade in it, from the database: the bars since its last split or bonus, and the cost schedule's round trip."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from algo.backtest.costs.schedule_store import import_files
from algo.data.store.instruments import InstrumentRepo
from algo.data.store.migrate import migrate
from algo.market import stock_profile

pytestmark = pytest.mark.integration
TODAY = date(2026, 11, 20)
NOW = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
CONFIG = Path(__file__).resolve().parents[3] / "config/cost_schedules"


@pytest.fixture
def env(conn):
    migrate(conn)
    repo = InstrumentRepo(conn)
    x = repo.add_exchange("XNSE", "IN", "Asia/Kolkata", "INR", "NSE")
    return conn, repo.add_instrument(x, "AAA"), repo.add_instrument(x, "EMPTY")


def bars(conn, iid, n, start_price=100.0, volume=1_000_000, first_day=None):
    d, out = first_day or TODAY, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    for k, day in enumerate(out[::-1]):
        p = start_price + (k % 5)
        conn.execute(
            "INSERT INTO bar_1d (instrument_id, ts, open, high, low, close, volume, series, source, dataset_version, ingested_at) VALUES (%s,%s::date + time '03:45',%s,%s,%s,%s,%s,'EQ','nse',1,now())",
            (iid, day, p, p + 1, p - 1, p, volume),
        )


def test_a_stock_with_bars_has_a_profile_as_of_its_last_day_and_one_without_has_none(env):
    conn, aaa, empty = env
    bars(conn, aaa, 60)
    got = stock_profile.load(conn, aaa)
    assert got is not None and got.day == TODAY and got.bars == 60
    assert (
        got.profile is not None
        and got.profile["atr"] > 0
        and got.profile["stop_distance"] == pytest.approx(2 * got.profile["atr"])
    )
    assert stock_profile.load(conn, empty) is None


def test_too_few_bars_give_a_load_with_no_profile_rather_than_a_guess(env):
    conn, aaa, _ = env
    bars(conn, aaa, 10)
    got = stock_profile.load(conn, aaa)
    assert got is not None and got.profile is None and got.bars == 10


def test_only_bars_since_the_last_split_or_bonus_count(env):
    conn, aaa, _ = env
    bars(conn, aaa, 80)
    split_day = TODAY - timedelta(days=20)
    conn.execute(
        "INSERT INTO corporate_action (instrument_id,ex_date,kind,status,num,den,subject,knowledge_time,knowledge_time_source,source,raw_checksum,ingested_at)"
        " VALUES (%s,%s,'split','ok',2,1,'t',%s,'ex_date_proxy','nse','x',%s)",
        (aaa, split_day, NOW, NOW),
    )
    got = stock_profile.load(conn, aaa)
    assert (
        got is not None and got.bars < 20 and got.profile is None
    )  # 14 sessions are not enough for an ATR, so none is invented


def test_the_round_trip_cost_needs_a_schedule_and_shrinks_as_the_order_grows(env):
    conn, aaa, _ = env
    args = dict(day=TODAY, price=Decimal(100), adv=Decimal(10**9))
    assert (
        stock_profile.round_trip_pct(conn, qty=Decimal(200), **args) is None
    )  # no cost schedule in this database
    import_files(conn, CONFIG, now=NOW)
    small = stock_profile.round_trip_pct(conn, qty=Decimal(20), **args)  # Rs 2,000
    large = stock_profile.round_trip_pct(conn, qty=Decimal(2000), **args)  # Rs 2,00,000
    assert (
        small is not None and large is not None and small > large > 0
    )  # fixed charges weigh more on a small order
