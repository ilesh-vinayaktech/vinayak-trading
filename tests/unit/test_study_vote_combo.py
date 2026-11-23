"""study_vote_combo.py's built-in checks: recent window, agreed buy rules, AND vs count votes."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_vote_combo  # noqa: E402


def test_study_vote_combo_selftest():
    study_vote_combo.selftest()
