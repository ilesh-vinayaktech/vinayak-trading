# ruff: noqa: E501
"""The owner's frozen candidate (2026-11-20) as a registered strategy definition: 12-1 momentum, 20 positions, 100-day-average exit, on the DAILY cadence (the language has one cadence per strategy).
CHOSEN AFTER DEVELOPMENT RESULTS (scripts/study_momentum_deep.py section 4), so it is a development-selected candidate, not a pre-registered one. Differences from that study, stated: the universe is the runner's
point-in-time members (Nifty 200), not 2,034 liquid stocks; entry is the top 20% of members by 12-1 return (not the top 40 names) and only while above the 100-day average; entries and exits are decided every day.
usage: register_frozen_candidate.py [--dry-run] [--db URL] [--by NAME]"""

import argparse
import os
import sys
from datetime import UTC, datetime

import psycopg

from algo.factory import registry
from algo.factory.dsl import StrategyDef

DEFN = StrategyDef.model_validate(
    {
        "strategy_id": "MOM12_1_DMA100_D", "version": 1, "universe": "MEMBERS", "timeframe": "DAILY", "rebalance": "DAILY",
        "description": "Frozen candidate 2026-11-20 (development-selected): top 20% of members by 12-month return skipping the latest month, bought only above the 100-day average, 20 equal positions, sold when the close falls below the 100-day average.",
        "entry": {"all": [{"feature": "ret_252_21d", "op": "TOP_PERCENT", "value": 20}, {"feature": "dist_sma_100d", "op": ">=", "value": 0}]},
        "exit": {"any": [{"feature": "dist_sma_100d", "op": "<", "value": 0}]},
        "ranking": {"feature": "ret_252_21d", "order": "DESC"},
        "position": {"max_positions": 20, "sizing": "EQUAL_WEIGHT"}, "risk": {"max_position_percent": 10},
    }
)  # fmt: skip

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
    ap.add_argument("--by", default="owner")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    print(
        f"{DEFN.strategy_id} v{DEFN.version} sha {DEFN.sha256[:16]} warm-up {DEFN.warmup_bars()} sessions, features {sorted(DEFN.required_features())}"
    )
    if a.dry_run:
        sys.exit(0)
    if not a.db:
        sys.exit("error: pass --db or set ALGO_DB_URL")
    with psycopg.connect(a.db, autocommit=True) as conn:
        if registry.versions(conn, DEFN.strategy_id):
            sys.exit("already registered: nothing written")
        print(
            "registered row",
            registry.register(
                conn,
                DEFN,
                by=a.by,
                reason="owner's frozen candidate 2026-11-20, chosen after development results",
                now=datetime.now(UTC),
            ),
        )
