# ruff: noqa: E501
"""MOMENTUM_12M_D: same logic as the pre-registered MOMENTUM_12M_M (top 20% by 12-month return, sell in the weakest 50%, 15 equal positions), decided every DAILY session instead of monthly.
A NEW id, so MOMENTUM_12M_M and its consumed holdout stay untouched. Not tuned: every number is copied from MOMENTUM_12M_M.
usage: register_momentum_12m_d.py [--dry-run] [--db URL] [--by NAME]"""

import argparse
import os
import sys
from datetime import UTC, datetime

import psycopg

from algo.factory import registry
from algo.factory.dsl import StrategyDef

DEFN = StrategyDef.model_validate(
    {
        "strategy_id": "MOMENTUM_12M_D", "version": 1, "universe": "MEMBERS", "timeframe": "DAILY", "rebalance": "DAILY",
        "description": "Same as MOMENTUM_12M_M but decided daily: hold the strongest 20% of stocks by 12-month return; sell when one falls into the weakest 50%.",
        "entry": {"all": [{"feature": "ret_252d", "op": "TOP_PERCENT", "value": 20}]},
        "exit": {"any": [{"feature": "ret_252d", "op": "BOTTOM_PERCENT", "value": 50}]},
        "ranking": {"feature": "ret_252d", "order": "DESC"},
        "position": {"max_positions": 15, "sizing": "EQUAL_WEIGHT"}, "risk": {"max_position_percent": 10},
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
                reason="daily-cadence twin of MOMENTUM_12M_M, same logic, new id",
                now=datetime.now(UTC),
            ),
        )
