"""When is an AI call right? The model is asked for up (more than about 1%), down (less than about -1%) or sideways (within about 1%) over the horizon; the same thresholds judge it afterwards."""

import pytest

from algo.ai_review.score import THRESHOLD, hit


@pytest.mark.parametrize(
    ("direction", "ret", "right"),
    [
        ("up", 0.03, True),
        ("up", 0.0101, True),
        ("up", 0.01, False),
        ("up", -0.02, False),
        ("down", -0.03, True),
        ("down", -0.01, False),
        ("down", 0.02, False),
        ("sideways", 0.0, True),
        ("sideways", 0.0099, True),
        ("sideways", -0.0099, True),
        ("sideways", 0.02, False),
        ("sideways", -0.02, False),
    ],
)
def test_each_direction_is_judged_against_the_stocks_own_return(direction, ret, right):
    assert hit(direction, ret) is right


def test_the_threshold_is_the_one_the_model_was_told_and_an_unknown_direction_is_an_error():
    assert THRESHOLD == 0.01
    with pytest.raises(ValueError):
        hit("moon", 0.5)
