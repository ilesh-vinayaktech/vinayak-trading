"""The study's own setting and grid for a definition whose exit is a trend rule (no percentile share to vary)."""

from algo.factory import study
from algo.factory.dsl import StrategyDef

BASE = {
    "strategy_id": "TEST_TREND_EXIT", "version": 1, "description": "x", "universe": "MEMBERS", "timeframe": "DAILY",
    "entry": {"all": [{"feature": "ret_252d", "op": "TOP_PERCENT", "value": 20}]},
    "exit": {"any": [{"feature": "dist_sma_100d", "op": "<", "value": 0}]},
    "ranking": {"feature": "ret_252d"}, "position": {"max_positions": 20}, "risk": {"max_position_percent": 10},
}  # fmt: skip


def test_a_trend_exit_has_only_a_position_count_to_vary():
    d = StrategyDef.model_validate(BASE)
    assert study.own_setting(d) == {"max_positions": 20}
    assert study.grid_around(study.own_setting(d)) == {"max_positions": [10, 20, 30]}


def test_a_share_exit_keeps_both_knobs():
    raw = {**BASE, "exit": {"any": [{"feature": "ret_252d", "op": "BOTTOM_PERCENT", "value": 50}]}}
    d = StrategyDef.model_validate(raw)
    assert study.own_setting(d) == {"max_positions": 20, "exit_share": 50}
    assert study.grid_around(study.own_setting(d)) == {
        "max_positions": [10, 20, 30],
        "exit_share": [30, 50, 70],
    }
