"""What the person calls the strategy behind an order: the saved strategy's name, else its definition's own name, else the id as words; short enough for a table cell and a chat message."""

from algo.paper.strategy_name import MAX, display


def test_the_saved_name_wins_then_the_definitions_name_then_the_id_as_words():
    assert display("Momentum 12-1 daily", "ignored", "dsl") == "Momentum 12-1 daily"
    assert (
        display(None, "MOMENTUM_12M_M v1 2016-2022 stop2 fixed", "dsl")
        == "MOMENTUM_12M_M v1 2016-2022 stop2 fixed"
    )
    assert display(None, None, "trend_pullback") == "Trend pullback"
    assert display("", "", "rise_tilt") == "Rise tilt"  # empty is no name


def test_a_long_name_is_cut_with_an_ellipsis_and_a_short_one_is_left_alone():
    assert display("X" * MAX, None, "s") == "X" * MAX
    out = display("X" * (MAX + 20), None, "s")
    assert len(out) == MAX and out.endswith("…")
