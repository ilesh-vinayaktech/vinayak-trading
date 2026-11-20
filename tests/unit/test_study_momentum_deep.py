"""study_momentum_deep.py's built-in checks: exits, no entry below the average, suspended exit day, rank percentiles, causal score."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_momentum_deep  # noqa: E402


def test_study_momentum_deep_selftest():
    study_momentum_deep.selftest()
