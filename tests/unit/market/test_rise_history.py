from datetime import date, timedelta

from algo.market.rise_history import path

D = date(2026, 11, 20)


def row(iid, sym, prob, closes, gone=False):
    """closes: the call day's close, then each following session's (None when not traded yet)."""
    cd: list[object] = []
    for k in range(6):
        c = closes[k] if k < len(closes) else None
        cd += [c, D + timedelta(days=k) if c is not None else None]
    return (iid, sym, sym, prob, gone, *cd)


def test_each_pick_shows_its_change_since_the_call_day_close_and_none_for_sessions_not_traded_yet():
    rows = [
        row(1, "A", 0.9, [100, 110, 121]),
        row(2, "B", 0.1, [100, 90]),
        row(3, "C", 0.5, [100, 100, 100]),
        row(4, "D", 0.4, [100, 100, 100]),
    ]
    out = path(rows, 1)
    assert [s["symbol"] for s in out["top"]] == ["A"] and [s["symbol"] for s in out["bottom"]] == [
        "B"
    ]
    assert out["top"][0]["returns"] == [10.0, 21.0, None, None, None]
    assert out["top"][0]["price"] == 100.0 and out["top"][0]["prices"] == [
        110.0,
        121.0,
        None,
        None,
        None,
    ]
    assert out["bottom"][0]["returns"] == [-10.0, None, None, None, None]
    assert out["market_median_pct"] == [0.0, 0.0, None, None, None]  # median of +10, -10, 0, 0
    assert out["sessions"][0] == (D + timedelta(days=1)).isoformat() and out["sessions"][2] is None


def test_a_delisted_stock_is_never_a_pick_but_still_counts_for_the_median_and_nothing_is_empty():
    out = path([row(1, "A", 0.9, [100, 100], gone=True), row(2, "B", 0.2, [100, 110])], 5)
    assert [s["symbol"] for s in out["top"]] == ["B"] and out["stocks"] == 2
    assert path([], 15)["top"] == [] and path([], 15)["market_median_pct"] == [None] * 5
