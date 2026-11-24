"""study_analyst_score.py's built-in checks: causal scores, riser > faller, no score before 200 bars."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_analyst_score  # noqa: E402


def test_study_analyst_score_selftest():
    study_analyst_score.selftest()
