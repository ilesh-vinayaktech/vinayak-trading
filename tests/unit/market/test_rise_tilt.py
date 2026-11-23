# ruff: noqa: E501
"""The rise-odds basket rule D, the pure parts: the frozen numbers, the weekly decision days, the buffered target set, the BUY / HOLD / SELL walk and its determinism.
(The rule's evidence: scripts/study_rise_odds_tilt.py. Stored rows, the nightly run and the route are in the integration tests.)"""

from datetime import date

import pandas as pd

from algo.market import rise_tilt as rt


def test_the_rule_is_the_frozen_one():
    assert (rt.BUY_PCT, rt.KEEP_PCT, rt.RULE_VERSION) == (95.0, 80.0, "tilt1")


def test_the_decision_day_is_the_first_session_of_each_iso_week():
    days = [
        date(2024, 1, 1),
        date(2024, 1, 2),
        date(2024, 1, 5),
        date(2024, 1, 8),
        date(2024, 1, 10),
        date(2024, 1, 15),
    ]  # Mon Tue Fri | Mon Wed | Mon
    assert rt.week_starts(days) == [True, False, False, True, False, True]
    assert rt.week_starts([date(2024, 1, 3)]) == [
        True
    ]  # the first day of the series starts the first week, even mid-week
    assert rt.week_starts([]) == []
    assert rt.week_starts([date(2023, 12, 29), date(2024, 1, 1)]) == [
        True,
        True,
    ]  # the ISO week changes across the year end too


def test_a_stock_enters_at_95_and_stays_while_80_or_more():
    pct = {1: 96.0, 2: 94.9, 3: 85.0, 4: 79.9, 5: 95.0}
    assert rt.target_set(pct, held=set()) == {1, 5}  # 95 exactly enters; 94.9 does not
    assert rt.target_set(pct, held={2, 3, 4}) == {
        1,
        2,
        3,
        5,
    }  # held 94.9 and 85 stay (both 80 or more); held 79.9 leaves
    assert rt.target_set(pct, held={4}) == {1, 5}  # held but under 80 leaves
    assert rt.target_set({}, held={1}) == set()  # a held stock that is no longer scored leaves


def test_a_held_stock_between_80_and_95_stays_but_is_not_bought_when_flat():
    pct = {7: 88.0}
    assert rt.target_set(pct, held=set()) == set()
    assert rt.target_set(pct, held={7}) == {7}


def scores(rows):
    return pd.DataFrame(rows, columns=["day", "instrument_id", "pct"])


def test_the_walk_buys_holds_and_sells_on_the_weekly_decision_days_only():
    mon, tue, wed = date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)
    nxt = date(2024, 1, 8)  # the next Monday
    out = rt.run(
        scores(
            [
                (mon, 1, 97.0), (mon, 2, 50.0),
                (tue, 1, 40.0), (tue, 2, 99.0),  # not a decision day: nothing changes, stock 1 is still held although it fell to 40
                (wed, 1, 60.0), (wed, 2, 99.0),
                (nxt, 1, 60.0), (nxt, 2, 99.0),  # decision day: 1 is under 80 and leaves, 2 enters
            ]
        )
    )  # fmt: skip
    rows = {
        (r.day, r.instrument_id): (r.action, r.in_position, r.entry_day) for r in out.itertuples()
    }
    assert rows[(mon, 1)] == ("BUY", True, mon)
    assert (mon, 2) not in rows  # never held: no row
    assert rows[(tue, 1)] == ("HOLD", True, mon) and (tue, 2) not in rows
    assert rows[(wed, 1)] == ("HOLD", True, mon)
    assert rows[(nxt, 1)] == ("SELL", False, None)
    assert rows[(nxt, 2)] == ("BUY", True, nxt)


def test_a_stock_that_stops_being_scored_is_sold_on_the_next_decision_day():
    mon, tue, nxt = date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 8)
    out = rt.run(
        scores([(mon, 1, 96.0), (tue, 2, 10.0), (nxt, 2, 10.0)])
    )  # stock 1 has no score on the next decision day
    last = out[out.day == nxt]
    assert list(last.instrument_id) == [1] and last.iloc[0].action == "SELL"
    tue_row = out[(out.day == tue) & (out.instrument_id == 1)].iloc[0]
    assert tue_row.action == "HOLD" and pd.isna(
        tue_row.pct
    )  # held but unscored that day: kept, with no rank


def test_the_walk_is_deterministic_and_never_looks_ahead():
    rows = []
    for k, d in enumerate(pd.bdate_range("2024-01-01", periods=40).date):
        for i in range(1, 30):
            rows.append((d, i, float((i * 7 + k * 13) % 100)))
    a, b = rt.run(scores(rows)), rt.run(scores(rows))
    pd.testing.assert_frame_equal(a, b)
    cut_day = date(2024, 1, 26)  # the calls up to a day do not depend on any later day
    short = rt.run(scores([r for r in rows if r[0] <= cut_day]))
    pd.testing.assert_frame_equal(
        a[a.day <= cut_day].reset_index(drop=True), short.reset_index(drop=True)
    )


def test_the_ranks_are_kept_on_the_rows_of_held_stocks():
    mon = date(2024, 1, 1)
    out = rt.run(scores([(mon, 1, 97.5)]))
    assert float(out.iloc[0].pct) == 97.5
