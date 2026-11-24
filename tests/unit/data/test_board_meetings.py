"""NSE's board-meetings list -> typed meetings (shape taken from the real feed, 2026-11-24)."""

import json
from datetime import UTC, date, datetime

from algo.data.board_meetings import parse


def row(**kw):
    base = {
        "bm_symbol": "LATTEYS",
        "bm_date": "05-Dec-2026",
        "bm_purpose": "Financial Results",
        "bm_desc": "To consider the financial results",
        "bm_timestamp": "29-Oct-2026 16:10:39",
    }
    return {**base, **kw}


def test_a_results_meeting_is_told_from_other_business_by_its_purpose_or_description():
    got = parse(json.dumps([
        row(),
        row(bm_symbol="B", bm_purpose="Board Meeting Intimation", bm_desc="Board Meeting to consider Buyback."),
        row(bm_symbol="C", bm_purpose="Board Meeting Intimation", bm_desc="to approve the unaudited results"),
    ]).encode())  # fmt: skip
    assert [m.kind for m in got] == ["results", "meeting", "results"]
    assert got[0].day == date(2026, 12, 5) and got[0].announced_at == datetime(
        2026, 10, 29, 16, 10, 39, tzinfo=UTC
    )


def test_rows_without_a_symbol_or_a_readable_date_are_skipped_and_a_bad_timestamp_is_not_fatal():
    got = parse(
        json.dumps(
            [row(bm_symbol=""), row(bm_date="-"), row(bm_date=None), row(bm_timestamp="soon")]
        ).encode()
    )
    assert len(got) == 1 and got[0].announced_at is None
