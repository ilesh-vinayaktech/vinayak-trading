"""The last day a Kite daily-candle load may read: today's candle is only complete after the close, and a run that starts earlier (the 09:05 revise takes 20 minutes and crosses the 09:15 open) must not store the unfinished one.
2026-11-23: it did, the evening load never overwrites a stored candle, and the reconcile compared NSE's final close with a morning snapshot."""

from datetime import UTC, date, datetime, timedelta

import pytest

from algo.data.kite_ingest import load_end


def at(h, m, day=23):
    """An IST wall-clock time on 2026-11-<day> (the 23rd is a Monday), as the UTC instant the job's clock gives."""
    return datetime(2026, 11, day, h, m, tzinfo=UTC) - timedelta(
        hours=5, minutes=30
    )  # IST is UTC+5:30 all year


@pytest.mark.parametrize(
    ("h", "m", "expected"),
    [
        (9, 5, date(2026, 11, 22)),  # the morning revise: yesterday at most
        (9, 48, date(2026, 11, 22)),  # still running at 09:48, the session is open
        (15, 29, date(2026, 11, 22)),  # before the close
        (
            15,
            45,
            date(2026, 11, 22),
        ),  # the close was minutes ago: the official close is not final yet
        (16, 0, date(2026, 11, 23)),  # after the close: today's candle is whole
        (17, 0, date(2026, 11, 23)),  # the evening load
        (23, 59, date(2026, 11, 23)),
    ],
)
def test_today_counts_only_from_four_in_the_afternoon_ist(h, m, expected):
    assert load_end(at(h, m)) == expected


def test_the_day_is_the_indian_day_not_the_utc_day():
    # 21:00 UTC on the 22nd is 02:30 IST on the 23rd: before the open, so the answer is the 22nd (the 22nd, a Sunday, has no candle: harmless)
    assert load_end(datetime(2026, 11, 22, 21, 0, tzinfo=UTC)) == date(2026, 11, 22)


def test_naive_times_are_refused_because_the_answer_depends_on_the_zone():
    with pytest.raises(ValueError):
        load_end(datetime(2026, 11, 23, 9, 5))  # noqa: DTZ001 - naive on purpose
