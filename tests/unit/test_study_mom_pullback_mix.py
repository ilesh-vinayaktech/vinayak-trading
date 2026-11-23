"""study_mom_pullback_mix.py's built-in check: the never-rebalanced sleeve mix."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_mom_pullback_mix  # noqa: E402


def test_study_mom_pullback_mix_selftest():
    study_mom_pullback_mix.selftest()
