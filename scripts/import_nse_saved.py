"""Load NSE pages saved from a browser.
usage: import_nse_saved.py --links            the three pages to open and save today
       import_nse_saved.py FILE... [--db URL] load saved files (file time = when it was saved)"""

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from algo.core.clock import SystemClock
from algo.data.lake import LocalLake
from algo.data.nse_saved import links, load_saved

ap = argparse.ArgumentParser()
ap.add_argument("files", nargs="*", type=Path)
ap.add_argument("--links", action="store_true")
ap.add_argument("--db", default=os.environ.get("ALGO_DB_URL"))
ap.add_argument("--lake", type=Path, default=Path("data/lake"))
a = ap.parse_args()
now = SystemClock().now()

if a.links:
    print("\n".join(links(now.date())))
    sys.exit(0)
if not a.files or not a.db:
    ap.error("give saved files and --db (or ALGO_DB_URL)")

failed = 0
with psycopg.connect(a.db, autocommit=True) as conn:
    for f in a.files:
        try:
            saved_at = datetime.fromtimestamp(f.stat().st_mtime, UTC)
            print(load_saved(conn, LocalLake(a.lake), f.read_bytes(), saved_at, now))
        except Exception as e:  # one bad file must not stop the others
            failed += 1
            print(f"FAILED {f.name}: {type(e).__name__}: {e}")
sys.exit(1 if failed else 0)
