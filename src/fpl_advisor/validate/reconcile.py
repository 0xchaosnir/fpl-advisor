"""Score reconciliation validation."""
from dataclasses import dataclass
from typing import List, Optional

from fpl_advisor.data.db import Database
from fpl_advisor.errors import ReconciliationError
from fpl_advisor.logging import get_logger

logger = get_logger(__name__)


@dataclass
class ReconciliationResult:
    """Result of score reconciliation."""
    computed_points: int
    official_points: int
    matches: bool
    details: dict


class Reconciler:
    """Reconcile computed GW points with official points."""

    def __init__(self, db: Database):
        self.db = db

    def reconcile_gameweek(self, gameweek: int) -> ReconciliationResult:
        """Reconcile computed points for a gameweek with official points."""
        # Get official points from my_gw
        my_gw = self.db.get_my_gw(gameweek)
        if not my_gw:
            raise ReconciliationError(
                f"No official data for GW {gameweek}",
                computed=0, official=0,
            )

        official_points = my_gw["points"]
        transfers_cost = my_gw["transfers_cost"]

        # Get picks
        picks = self.db.get_my_picks(gameweek)
        if not picks:
            raise ReconciliationError(
                f"No picks for GW {gameweek}",
                computed=0, official=official_points,
            )

        # Separate starters and bench
        starters = [p for p in picks if p["slot"] <= 11]
        bench = [p for p in picks if p["slot"] > 11]

        # Get player GW stats for all 15 players
        player_stats = {}
        for p in picks:
            stats = self.db.get_player_gw(p["player_id"], gameweek)
            if stats:
                player_stats[p["player_id"]] = stats

        # Compute points for starters
        starter_points = 0
        starter_breakdown = []

        for pick in starters:
            pid = pick["player_id"]
            stats = player_stats.get(pid)
            if not stats:
                # Player didn't play
                pts = 0
                breakdown = {"minutes": 0, "started": False}
            else:
                pts = stats["points"]
                breakdown = {
                    "minutes": stats["minutes"],
                    "started": stats["started"],
                    "goals": stats["goals"],
                    "assists": stats["assists"],
                    "clean_sheets": stats["clean_sheets"],
                    "saves": stats["saves"],
                    "bonus": stats["bonus"],
                    "bps": stats["bps"],
                }

            # Apply captain multiplier
            multiplier = pick["multiplier"]
            counted = pts * multiplier
            starter_points += counted

            starter_breakdown.append({
                "player_id": pid,
                "slot": pick["slot"],
                "raw_points": pts,
                "multiplier": multiplier,
                "counted_points": counted,
                "breakdown": breakdown,
            })

        # For now, assume no autosubs (will be handled by autosub module)
        # Bench points don't count unless Bench Boost
        bench_points = 0
        bench_breakdown = []
        for pick in bench:
            pid = pick["player_id"]
            stats = player_stats.get(pid)
            pts = stats["points"] if stats else 0
            bench_points += pts
            bench_breakdown.append({
                "player_id": pid,
                "slot": pick["slot"],
                "raw_points": pts,
                "counted": False,
            })

        # Total computed (starters only, minus transfer cost)
        computed_total = starter_points - transfers_cost

        details = {
            "starter_points": starter_points,
            "bench_points": bench_points,
            "transfers_cost": transfers_cost,
            "starters": starter_breakdown,
            "bench": bench_breakdown,
        }

        matches = computed_total == official_points

        if not matches:
            logger.error(
                "Reconciliation failed",
                gameweek=gameweek,
                computed=computed_total,
                official=official_points,
                diff=computed_total - official_points,
            )
            raise ReconciliationError(
                f"GW {gameweek}: computed {computed_total} != official {official_points}",
                computed=computed_total,
                official=official_points,
                details=details,
            )

        logger.info("Reconciliation passed", gameweek=gameweek, points=computed_total)
        return ReconciliationResult(
            computed_points=computed_total,
            official_points=official_points,
            matches=True,
            details=details,
        )