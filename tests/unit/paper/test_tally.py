"""The votes of several strategies on one day. ENGINEERING_TEST_ONLY: synthetic targets."""

from decimal import Decimal as D

from algo.paper.runner import tally

HELD = {7: D(10), 8: D(5)}


def test_each_strategy_that_targets_a_stock_not_held_is_a_buy_vote_with_its_weight():
    buys, sells, _ = tally(
        [
            ("A", {1, 2, 7}, {1: D("0.1"), 7: D("0.1")}),
            ("B", {1, 2, 7}, {1: D("0.2"), 2: D("0.1")}),
        ],
        HELD,
    )
    assert buys == {
        1: [("A", D("0.1")), ("B", D("0.2"))],
        2: [("B", D("0.1"))],
    }  # 7 is held: not a buy
    assert sells == {7: ["B"]}  # B covers 7 and dropped it; neither covers 8, so 8 has no vote


def test_a_held_stock_a_strategy_covers_but_no_longer_targets_is_a_sell_vote():
    _, sells, cover = tally(
        [("A", {7, 8}, {7: D("0.1")}), ("B", {7, 8}, {}), ("C", {7}, {8: D("0.1")})], HELD
    )
    assert sells == {8: ["A", "B"], 7: ["B", "C"]}  # C does not cover 8: its silence is not a vote
    assert cover == {7: 3, 8: 2}


def test_a_strategy_that_keeps_what_it_has_votes_for_nothing_but_still_covers():
    buys, sells, cover = tally([("A", {7, 8}, None), ("B", {7}, {7: D("0.1")})], HELD)
    assert (buys, sells) == ({}, {})
    assert cover == {7: 2, 8: 1}
