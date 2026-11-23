# ruff: noqa: E501
"""Count of ideas tried in research scripts (the registry only sees Strategy Tester trials), and what luck alone gives from that many tries.
Add one row per new study to data/research/trial_ledger.csv (date,script,variants,verdict); variants = how many strategies/settings it compared (1 = unknown lower bound).
usage: trial_ledger.py            prints N, the Bonferroni t and the expected-best t that a dev-period survivor must clear"""

import csv
import math
from pathlib import Path
from statistics import NormalDist

LEDGER = Path(__file__).resolve().parents[1] / "data/research/trial_ledger.csv"


def thresholds(n: int) -> tuple[float, float]:
    """(Bonferroni two-sided 5% t, expected best t among n independent null tries) - normal approximation."""
    z = NormalDist().inv_cdf
    return z(1 - 0.05 / (2 * n)), z(1 - 1 / n) if n > 1 else 0.0


def selftest() -> None:
    b, e = thresholds(1)
    assert abs(b - 1.96) < 0.01 and e == 0.0
    b, e = thresholds(100)
    assert 3.4 < b < 3.5 and 2.3 < e < 2.4, (b, e)
    assert math.isfinite(thresholds(10_000)[0])


if __name__ == "__main__":
    selftest()
    rows = list(csv.DictReader(LEDGER.open()))
    n = sum(int(r["variants"]) for r in rows)
    b, e = thresholds(n)
    print(
        f"{len(rows)} studies, >= {n} ideas tried; a dev-period pass needs |t| >= {b:.2f} (Bonferroni), luck alone expects a best t of {e:.2f}"
    )
