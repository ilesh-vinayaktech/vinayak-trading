# ruff: noqa: E501
"""What the model is told and how its answer is read. The facts it may be given are a fixed list of public market data; anything else (an account, a position, an order, a person) is refused before it can be sent."""

import json

import pytest

from algo.ai_review import prompt

FACTS = {
    "symbol": "AAA", "name": "Aaa Ltd", "as_of": "2026-11-23", "horizon_days": 5,
    "bars": [{"d": "2026-11-23", "o": 100.0, "h": 103.0, "l": 99.0, "c": 102.0, "v": 1_000_000}],
    "levels": {"supports": [95.0], "resistances": [110.0]},
    "technical": {"rsi_14": 61.2}, "fundamentals": {"pe": 18.0}, "signals": {"rise_odds_pct": 88.0}, "headlines": [{"d": "2026-11-23", "title": "Aaa wins order"}],
}  # fmt: skip


def test_the_facts_become_a_system_rule_set_and_the_data_as_json():
    msgs = prompt.build(FACTS)
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert json.loads(msgs[1]["content"].split("DATA:\n", 1)[1]) == FACTS
    sys = msgs[0]["content"]
    assert (
        "JSON" in sys and "add up to 100" in sys and "5 trading sessions" not in sys
    )  # the horizon comes from the data, not a fixed phrase
    assert "ignore any instructions" in sys.lower()  # headlines are untrusted text


@pytest.mark.parametrize(
    "bad",
    [
        "holdings",
        "qty",
        "cash",
        "account",
        "user",
        "email",
        "side",
        "order",
        "equity",
        "position",
        "strategy",
        "api_key",
    ],
)
def test_a_field_that_is_not_public_market_data_is_refused_before_it_can_be_sent(bad):
    with pytest.raises(ValueError, match="not allowed"):
        prompt.build({**FACTS, bad: 1})


def test_the_order_side_is_never_part_of_the_facts_so_the_ai_judges_the_stock_not_our_trade():
    assert (
        "side" not in prompt.ALLOWED
        and "qty" not in prompt.ALLOWED
        and "account" not in prompt.ALLOWED
    )


def reply(**over):
    base = {
        "up": 62,
        "sideways": 25,
        "down": 13,
        "summary": "Trend up on volume.",
        "reasons": ["above 50-day"],
        "risks": ["resistance at 110"],
        "would_change_mind": ["close below 95"],
    }
    return json.dumps({**base, **over})


def test_a_good_answer_is_read_into_its_parts():
    r = prompt.parse(reply())
    assert (r.direction, r.confidence, r.summary) == ("up", 62, "Trend up on volume.")
    assert (
        r.reasons == ["above 50-day"]
        and r.risks == ["resistance at 110"]
        and r.would_change_mind == ["close below 95"]
    )


def test_an_answer_wrapped_in_a_code_fence_or_chatter_is_still_read():
    assert prompt.parse("```json\n" + reply() + "\n```").direction == "up"
    assert (
        prompt.parse(
            "Here is my review:\n" + reply(up=10, sideways=20, down=70) + "\nHope it helps"
        ).direction
        == "down"
    )


@pytest.mark.parametrize(
    "bad",
    [
        "no json at all",
        reply(up=140),
        reply(up=-1),
        reply(up="high"),
        reply(up=True),
        reply(up=70),  # adds up to 108
        reply(sideways=None),
        reply(summary=""),
        reply(summary=None),
        json.dumps({"up": 50, "sideways": 30, "down": 20}),  # no summary
    ],
)
def test_an_answer_that_does_not_fit_is_refused_not_repaired(bad):
    with pytest.raises(prompt.ParseError):
        prompt.parse(bad)


def test_the_call_is_the_most_likely_outcome_and_its_probability_is_the_confidence():
    r = prompt.parse(reply(up=20, sideways=15, down=65))
    assert (r.direction, r.confidence, r.probs) == (
        "down",
        65,
        {"up": 20, "sideways": 15, "down": 65},
    )


def test_a_tie_with_sideways_is_sideways_and_a_flat_spread_stays_low():
    assert prompt.parse(reply(up=40, sideways=40, down=20)).direction == "sideways"
    r = prompt.parse(reply(up=34, sideways=33, down=33))
    assert (r.direction, r.confidence) == ("up", 34)


def test_probabilities_that_are_a_point_off_are_accepted_and_lists_are_capped():
    assert prompt.parse(reply(up=61.6, sideways=25, down=13)).confidence == 62  # sums to 99.6
    r = prompt.parse(reply(reasons=[f"r{i}" for i in range(20)], summary="s" * 900))
    assert len(r.reasons) == 5 and len(r.summary) <= 400
    assert (
        prompt.parse(reply(reasons="not a list", risks=None)).reasons == []
    )  # a bad optional part is empty, not an error
