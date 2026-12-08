"""Normalize API data to database schema."""
from datetime import datetime
from typing import Any, Dict, List, Optional

from fpl_advisor.paths import get_paths
from fpl_advisor.logging import get_logger
from fpl_advisor.data.db import Database
from fpl_advisor.data.api_models import (
    BootstrapStatic,
    ElementSummary,
    Entry,
    EntryHistory,
    Fixture,
    LiveData,
    PicksResponse,
    Transfer,
)

logger = get_logger(__name__)


class Normalizer:
    """Normalize FPL API data to database."""

    def __init__(self, db: Database):
        self.db = db

    def normalize_bootstrap(self, bootstrap: BootstrapStatic) -> None:
        """Normalize bootstrap data."""
        # Teams
        for team in bootstrap.teams:
            self.db.upsert_team(team.model_dump())

        # Players
        for player in bootstrap.elements:
            self.db.upsert_player(player.model_dump())

        logger.info("Normalized bootstrap", teams=len(bootstrap.teams), players=len(bootstrap.elements))

    def normalize_fixtures(self, fixtures: List[Fixture]) -> None:
        """Normalize fixtures."""
        for fixture in fixtures:
            self.db.upsert_fixture(fixture.model_dump())
        logger.info("Normalized fixtures", count=len(fixtures))

    def normalize_live(self, live: LiveData, gameweek: int) -> None:
        """Normalize live data for a gameweek."""
        for element in live.elements:
            stats = element.stats

            # Get fixture_id from explain (first entry)
            fixture_id = None
            if element.explain:
                fixture_id = element.explain[0].fixture

            # Build player_gw record
            player_gw = {
                "player_id": element.id,
                "gameweek": gameweek,
                "fixture_id": fixture_id,
                "minutes": stats.minutes,
                "started": stats.starts > 0,
                "points": stats.total_points,
                "goals": stats.goals_scored,
                "assists": stats.assists,
                "clean_sheets": stats.clean_sheets,
                "saves": stats.saves,
                "bonus": stats.bonus,
                "bps": stats.bps,
                "defensive_contribution": stats.defensive_contribution,
                "goals_conceded": stats.goals_conceded,
                "own_goals": stats.own_goals,
                "penalties_saved": stats.penalties_saved,
                "penalties_missed": stats.penalties_missed,
                "yellow_cards": stats.yellow_cards,
                "red_cards": stats.red_cards,
                "expected_goals": float(stats.expected_goals) if stats.expected_goals else None,
                "expected_assists": float(stats.expected_assists) if stats.expected_assists else None,
                "expected_goal_involvements": float(stats.expected_goal_involvements) if stats.expected_goal_involvements else None,
                "expected_goals_conceded": float(stats.expected_goals_conceded) if stats.expected_goals_conceded else None,
            }

            # Get xG/xA from explain if available
            for explain in element.explain:
                for stat in explain.stats:
                    if stat.identifier == "expected_goals":
                        player_gw["xg"] = stat.value
                    elif stat.identifier == "expected_assists":
                        player_gw["xa"] = stat.value

            self.db.upsert_player_gw(player_gw)

        logger.info("Normalized live data", gameweek=gameweek, players=len(live.elements))

    def normalize_picks(self, picks: PicksResponse, gameweek: int) -> None:
        """Normalize picks for a gameweek."""
        for pick in picks.picks:
            self.db.upsert_my_pick({
                "gameweek": gameweek,
                "slot": pick.position,
                "player_id": pick.element,
                "multiplier": pick.multiplier,
                "is_captain": pick.is_captain,
                "is_vice_captain": pick.is_vice_captain,
            })

        # Store gameweek summary
        eh = picks.entry_history
        chip = picks.active_chip
        self.db.upsert_my_gw({
            "gameweek": gameweek,
            "points": eh.points,
            "transfers_cost": eh.event_transfers_cost,
            "chip": chip,
            "bank": eh.bank,
            "value": eh.value,
            "rank": eh.rank,
            "overall_rank": eh.overall_rank,
            "total_points": eh.total_points,
            "event_transfers": eh.event_transfers,
            "points_on_bench": eh.points_on_bench,
        })

        logger.info("Normalized picks", gameweek=gameweek, picks=len(picks.picks))

    def normalize_entry_history(self, history: EntryHistory) -> None:
        """Normalize entry history."""
        for event in history.current:
            self.db.upsert_my_gw({
                "gameweek": event.event,
                "points": event.points,
                "transfers_cost": event.event_transfers_cost,
                "chip": None,  # Not in history, from picks
                "bank": event.bank,
                "value": event.value,
                "rank": event.rank,
                "overall_rank": event.overall_rank,
                "total_points": event.total_points,
                "event_transfers": event.event_transfers,
                "points_on_bench": event.points_on_bench,
            })

        logger.info("Normalized entry history", gameweeks=len(history.current))

    def normalize_transfers(self, transfers: List[Transfer], manager_id: int) -> None:
        """Normalize transfer history."""
        for transfer in transfers:
            self.db.insert_my_transfer({
                "gameweek": transfer.event,
                "out_player_id": transfer.element_out,
                "in_player_id": transfer.element_in,
                "out_price": transfer.element_out_cost,
                "in_price": transfer.element_in_cost,
                "time": transfer.time,
            })
        logger.info("Normalized transfers", count=len(transfers))

    def normalize_element_summary(self, summary: ElementSummary) -> None:
        """Normalize element summary (updates player with history)."""
        # The player is already in bootstrap, but we can update with history
        # For now, we just ensure the player exists
        player_data = summary.model_dump(exclude={"history", "history_past"})
        self.db.upsert_player(player_data)

        # Optionally store history in player_gw if we have fixture mapping
        # This would require matching fixtures by opponent/round

        logger.debug("Normalized element summary", player_id=summary.id)