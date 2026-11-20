"""study_entry_exit_matrix.py's built-in checks: next_true, ATR trail trigger, month-end picks, sharpe."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_entry_exit_matrix  # noqa: E402


def test_study_entry_exit_matrix_selftest():
    study_entry_exit_matrix.selftest()
