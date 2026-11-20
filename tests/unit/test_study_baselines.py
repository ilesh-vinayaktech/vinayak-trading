"""study_baselines.py's built-in checks: causal scores, month-end rebalance, top-k picks, seeded random, engine sanity."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_baselines  # noqa: E402


def test_study_baselines_selftest():
    study_baselines.selftest()
