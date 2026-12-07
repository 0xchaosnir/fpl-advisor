#!/usr/bin/env python3
"""
Daily snapshot job - captures point-in-time player data.
Run via Windows Task Scheduler or cron.
"""
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from fpl_advisor.paths import Paths
from fpl_advisor.data.db import Database
from fpl_advisor.data.snapshots import SnapshotManager
from fpl_advisor.clock import SystemClock, set_clock
from fpl_advisor.config import load_settings


def main():
    """Run snapshot job."""
    # Initialize
    base_path = Path(__file__).parent.parent
    paths = Paths(base_path)

    settings = load_settings(paths.settings_file)
    set_clock(SystemClock())

    db = Database(paths.db_file)
    snapshot_mgr = SnapshotManager(db)

    # Create snapshot
    result = snapshot_mgr.create_snapshot()

    print(f"Snapshot created: {result.timestamp}")
    print(f"  Players: {result.players_captured}")
    print(f"  Inserted: {result.inserted}")
    print(f"  Updated: {result.updated}")

    return 0


if __name__ == "__main__":
    sys.exit(main())