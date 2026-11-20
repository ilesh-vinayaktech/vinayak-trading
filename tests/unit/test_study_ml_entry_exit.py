"""study_ml_entry_exit.py's built-in checks: forward label alignment, purge rule, holding rows, first hit with validity, month-end picks."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import study_ml_entry_exit  # noqa: E402


def test_study_ml_entry_exit_selftest():
    study_ml_entry_exit.selftest()
