# ruff: noqa: E501
"""Freeze (--freeze) and then run once (--confirm-single-use) the two hold-strong strategies, trend_ride v2 and trend_pullback v2, on the 2025-2026 holdout window.

Directed by the owner on 2026-11-20 ("freeze these 2 strategies, run on 25/26"): an ad hoc read outside holdout policy v3's batch route, NON-CONFIRMATORY (same footing as the HOLD_SIGNAL_V1 read).
The run is scripts/study_hold_strong.py in its holdout mode: a pandas mirror of the two rules on liquid stocks, real DB cost schedules, 10 equal slots of Rs 10,000.
--freeze writes the spec (rules, settings, code hashes, cost schedules, success rule, disclosures) and its own hash. The run checks all of it, writes the consumed marker with an exclusive create (a second run is impossible, also after a failure), and only then reads the holdout window.
usage: run_holdout_hold_strong_v1.py --freeze | --confirm-single-use"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
W = ROOT / "data/research/hold_strong"
SPEC, MARKER, LOG = (
    W / "frozen_HOLD_STRONG_V1.json",
    W / "holdout_HOLD_STRONG_V1.consumed.json",
    W / "holdout_HOLD_STRONG_V1.log",
)
FILES = [
    "src/algo/strategies/hold_strong.py",
    "src/algo/strategies/trend_ride.py",
    "src/algo/strategies/trend_pullback.py",
    "scripts/study_hold_strong.py",
    "scripts/study_common.py",
    "scripts/run_holdout_hold_strong_v1.py",
]
ENV = {
    "STUDY_HOLDOUT": "1",
    "STUDY_SLOTS": "10",
    "STUDY_ORDER_VALUE": "10000",
    "STUDY_COOLDOWN": "20",
    "STUDY_NEAR": "0.90",
}

ap = argparse.ArgumentParser()
g = ap.add_mutually_exclusive_group(required=True)
g.add_argument("--freeze", action="store_true")
g.add_argument(
    "--confirm-single-use",
    action="store_true",
    help="I understand the 2025-2026 window is read exactly once",
)
a = ap.parse_args()
db = os.environ.get("ALGO_DB_URL") or sys.exit("error: ALGO_DB_URL not set")
cfg = json.loads((ROOT / "config/research_holdout.json").read_text())


def schedules() -> list[dict[str, object]]:
    with psycopg.connect(db) as conn:
        return [
            {
                "schedule_id": r[0],
                "version": r[1],
                "valid_from": str(r[2]),
                "valid_until": str(r[3]) if r[3] else None,
                "status": r[4],
                "doc_hash": r[5],
            }
            for r in conn.execute(
                "SELECT schedule_id, version, valid_from, valid_until, status, doc_hash FROM cost_schedule WHERE broker='zerodha' AND product='DELIVERY' ORDER BY valid_from"
            )
        ]


def digest(d: dict) -> str:  # type: ignore[type-arg]
    return hashlib.sha256(json.dumps(d, indent=2, sort_keys=True).encode()).hexdigest()


if a.freeze:
    if SPEC.exists():
        sys.exit(f"refusing: {SPEC.name} already exists; a frozen spec is never rewritten")
    W.mkdir(parents=True, exist_ok=True)
    spec = {
        "name": "HOLD_STRONG_V1",
        "frozen_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_head": subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
        ).stdout.strip(),
        "working_tree": "dirty (uncommitted work; the code hashes below pin the exact files)",
        "strategies": {
            "trend_ride": {
                "version": "2",
                "settings": {"breakout": 20, "near_high": 90, "cooldown": 20, "max_positions": 10},
            },
            "trend_pullback": {
                "version": "2",
                "settings": {
                    "trend_sma": 200,
                    "entry_rsi": 30,
                    "near_high": 90,
                    "cooldown": 20,
                    "max_positions": 10,
                },
            },
        },
        "rules": "strong = close over EMA50 and EMA50 up >= 0.5% in 10 sessions, close >= near_high% of its 252-session high, 126-session return in the top 20% of the liquid stocks that day; sell = 3 closes under EMA50 or close <= 22-session high - 4 x ATR14; no buy while a sell signal fired in the last `cooldown` sessions; entry trigger: breakout = close above the highest close of the previous 20 sessions; pullback = close above SMA200 and RSI5 < 30; strongest (126-session return) first; hold until a sell signal; signals at a close, filled at the next open",
        "universe": "liquid stocks: 20-session average turnover >= Rs 5 crore, Kite adjusted bars (a pandas mirror in the study script, NOT the engine and NOT Nifty 200 membership)",
        "costs": {
            "order_value_rs": 10000,
            "slots": 10,
            "model": "study_common.Costs: DB zerodha DELIVERY schedules + 5 bps slippage + 5 bps per 1% of bar volume, charged at entry for the whole round trip",
            "schedules": schedules(),
        },
        "code_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in FILES},
        "holdout_run": {
            "window": [cfg["holdout_start"], cfg["holdout_end"]],
            "env": ENV,
            "authorisation": "owner, 2026-11-20: 'freeze these 2 strategies, run on 25/26' (outside holdout policy v3's batch route; non-confirmatory)",
            "command": "scripts/study_hold_strong.py with the env above",
        },
        "preregistered_success_criteria": "per strategy, over 2025-01-01..2026-11-13: net portfolio CAGR > 0 AND net CAGR above the equal-weight liquid index's AND max drawdown shallower than the index's. Printed as HOLDOUT <family>: PASS/FAIL",
        "development_evidence": "2020-2024 (scripts/study_hold_strong.py, Rs 10k orders, 10 slots, cooldown 20, near high 90): breakout net CAGR 54.2% Calmar 1.55; pullback 35.7% Calmar 1.05; index 42.1% Calmar 1.01 (survivor-biased)",
        "disclosures": [
            "Sensitivity runs on 2020-2024 only (cooldown 0/10/20/40, slots 5/10/20, near-high 50-90%) were looked at; the defaults above were fixed before them and were not changed because of them.",
            "On 2026-11-20 the owner and the agent looked at trend_ride replays of ONE stock (BAJAJFINSV) through 2025-2026 while debugging chart signals; no rule or setting was changed because of it.",
            "The strategies' real engine / paper runner path is not what runs here: the study mirror uses liquid-stock ranks, the strategies rank Nifty 200 members.",
            "The holdout index benchmark is equal-weight and survivor-biased.",
        ],
        "amendments": [],
    }
    spec["spec_sha256_of_the_rest"] = digest(spec)
    SPEC.write_text(json.dumps(spec, indent=2, sort_keys=True))
    print(f"frozen: {SPEC} (sha256 {spec['spec_sha256_of_the_rest'][:12]}...)")
    sys.exit(0)

if not SPEC.exists():
    sys.exit("refusing: freeze first (--freeze)")
if MARKER.exists():
    sys.exit(f"refusing: the holdout was already read ({MARKER.name}); it is never run twice")
spec = json.loads(SPEC.read_text())
recorded = spec.pop("spec_sha256_of_the_rest")
if digest(spec) != recorded:
    sys.exit("refusing: the frozen spec was altered after it was hashed")
for f, h in spec["code_sha256"].items():
    if hashlib.sha256((ROOT / f).read_bytes()).hexdigest() != h:
        sys.exit(f"refusing: {f} changed since the freeze")
if spec["holdout_run"]["window"] != [cfg["holdout_start"], cfg["holdout_end"]]:
    sys.exit("refusing: the lock file's dates differ from the frozen run")
if schedules() != spec["costs"]["schedules"]:
    sys.exit("refusing: the cost schedules in the database differ from the frozen ones")
if not a.confirm_single_use:
    sys.exit("refusing: pass --confirm-single-use")

cmd = [sys.executable, "-u", str(ROOT / "scripts/study_hold_strong.py")]
env = {**os.environ, **spec["holdout_run"]["env"]}
with open(
    MARKER, "x"
) as fh:  # exclusive create: the read is consumed from this moment, whatever happens next
    json.dump(
        {
            "started_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "spec_sha256": recorded,
            "authorisation": spec["holdout_run"]["authorisation"],
            "command": cmd,
            "env": spec["holdout_run"]["env"],
        },
        fh,
        indent=2,
    )
print(
    f"all freeze checks passed; marker written; reading the holdout window {cfg['holdout_start']}..{cfg['holdout_end']} once",
    flush=True,
)
with open(LOG, "w") as lg:
    rc = subprocess.run(
        cmd, stdout=lg, stderr=subprocess.STDOUT, cwd=ROOT / "scripts", env=env, check=False
    ).returncode
m = json.loads(MARKER.read_text())
m.update(
    {
        "finished_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "returncode": rc,
        "log": LOG.name,
    }
)
MARKER.write_text(json.dumps(m, indent=2))
print(f"finished with return code {rc}; log {LOG}")
