"""study_mom_delivery.py's built-in check: composite rank sum, worst-delivery drop, offsets, causal momentum."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_mom_delivery  # noqa: E402


def test_study_mom_delivery_selftest():
    study_mom_delivery.selftest()
