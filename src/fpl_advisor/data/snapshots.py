"""Snapshot management - point-in-time data capture."""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

from ..clock import get_clock
from ..config import get_settings
from ..data.db import Database
from ..logging import get_logger

logger = get_logger(__name__)


@dataclass
class SnapshotResult:
    """Result of snapshot operation."""
    timestamp: str
    players_captured: int
    inserted: int
    updated: int


class SnapshotManager:
    """Manage point-in-time snapshots of player data."""

    def __init__(self, db: Database):
        self.db = db
        self.settings = get_settings()

    def create_snapshot(self, timestamp: Optional[datetime] = None) -> SnapshotResult:
        """Create a point-in-time snapshot of all player data.

        Idempotent: safe to run multiple times for same timestamp.
        """
        if timestamp is None:
            timestamp = get_clock().now()

        ts_str = timestamp.isoformat()

        # Get all players with current data
        players = self.db.fetchall("SELECT * FROM players")

        inserted = 0
        updated = 0

        for player in players:
            snapshot_data = {
                "ts": ts_str,
                "player_id": player["player_id"],
                "price": player["now_cost"],
                "form": player["form"],
                "ep_next": player["ep_next"],
                "chance_next": player["chance_of_playing_next_round"],
                "selected_by": player["selected_by_percent"],
                "transfers_in": 0,  # Would need historical data
                "transfers_out": 0,
            }

            # Check if already exists
            existing = self.db.fetchone(
                "SELECT 1 FROM snapshots WHERE ts = ? AND player_id = ?",
                (ts_str, player["player_id"])
            )

            if existing:
                updated += 1
            else:
                inserted += 1

            self.db.upsert_snapshot(snapshot_data)

        logger.info(
            "Snapshot created",
            timestamp=ts_str,
            players=len(players),
            inserted=inserted,
            updated=updated,
        )

        return SnapshotResult(
            timestamp=ts_str,
            players_captured=len(players),
            inserted=inserted,
            updated=updated,
        )

    def get_latest_snapshot(self) -> Optional[str]:
        """Get timestamp of latest snapshot."""
        result = self.db.fetchone("SELECT MAX(ts) as ts FROM snapshots")
        return result["ts"] if result and result["ts"] else None

    def get_snapshot(self, timestamp: str) -> List[Dict]:
        """Get all players for a specific snapshot."""
        return self.db.fetchall(
            "SELECT * FROM snapshots WHERE ts = ? ORDER BY player_id",
            (timestamp,)
        )

    def get_player_history(self, player_id: int, limit: int = 100) -> List[Dict]:
        """Get snapshot history for a player."""
        return self.db.fetchall(
            "SELECT * FROM snapshots WHERE player_id = ? ORDER BY ts DESC LIMIT ?",
            (player_id, limit)
        )