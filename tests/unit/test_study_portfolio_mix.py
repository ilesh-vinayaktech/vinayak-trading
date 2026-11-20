"""study_portfolio_mix.py's built-in checks: the market rule's masks and forced exit, no entry between the limits, capital-efficiency arithmetic."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_portfolio_mix  # noqa: E402


def test_study_portfolio_mix_selftest():
    study_portfolio_mix.selftest()
