from datetime import date

from algo.market.rise_history import summarise

D = date(2026, 11, 10)


def row(side, sym, ret, med=0.5):
    return (D, side, 1, sym, sym, 0.6, ret, med, 2000)


def test_a_top_pick_is_a_hit_above_the_market_median_and_a_bottom_pick_below_it():
    rows = [
        row("top", "A", 2.0),
        row("top", "B", -1.0),
        row("bottom", "C", -3.0),
        row("bottom", "D", -2.0),
        row("bottom", "E", 4.0),
    ]
    out = summarise(rows, 15)
    d = out["days"][0]
    assert (d["top_median_pct"], d["top_hit_pct"]) == (0.5, 50.0)
    assert (d["bottom_median_pct"], d["bottom_hit_pct"]) == (-2.0, 66.7)
    assert out["summary"]["top"] == {"days": 1, "excess_pct": 0.0, "hit_pct": 50.0}
    assert out["summary"]["bottom"]["excess_pct"] == -2.5


def test_a_pick_equal_to_the_median_is_not_a_hit_and_no_rows_is_empty():
    assert summarise([row("top", "A", 0.5)], 15)["days"][0]["top_hit_pct"] == 0.0
    out = summarise([], 15)
    assert out["days"] == [] and out["summary"]["top"] == {
        "days": 0,
        "excess_pct": None,
        "hit_pct": None,
    }
