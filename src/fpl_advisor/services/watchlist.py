"""Watchlist service - manages user's watchlist of players."""
from dataclasses import dataclass
from typing import List, Optional

from ..domain.xpts import XptsEngine
from ..domain.fixtures import FixturesModel
from ..domain.minutes import MinutesModel
from ..data.db import Database


@dataclass
class WatchlistEntry:
    """Entry in the watchlist."""
    player_id: int
    name: str
    position: str
    team: str
    price: float
    xpts_next: float
    xpts_horizon: float
    ci_90: tuple
    p_start: float
    expected_minutes: float
    confidence: str
    reason: str


@dataclass
class WatchlistResult:
    """Result of watchlist analysis."""
    gameweek: int
    entries: List[WatchlistEntry]
    total_tracked: int


class WatchlistService:
    """Service for managing and analyzing watchlist."""

    def __init__(
        self,
        db: Database,
        fixtures_model: FixturesModel,
        minutes_model: MinutesModel,
        xpts_engine: "XptsEngine",
    ):
        self.db = db
        self.fixtures = fixtures_model
        self.minutes = minutes_model
        self.xpts = xpts_engine

    def analyze(self, gameweek: int, player_ids: Optional[List[int]] = None) -> WatchlistResult:
        """Analyze watchlist players for a gameweek."""
        if player_ids is None:
            # For now, return empty - in future could load from persistent storage
            return WatchlistResult(
                gameweek=gameweek,
                entries=[],
                total_tracked=0,
            )

        entries = []
        for pid in player_ids:
            player = self.db.get_player(pid)
            if not player:
                continue

            pred = self.minutes.predict(pid, gameweek)
            est = self.xpts.predict_player_gw(pid, gameweek)
            horizon = self.xpts.predict_horizon(pid, gameweek)

            entries.append(WatchlistEntry(
                player_id=pid,
                name=f"{player['first_name']} {player['second_name']}",
                position=self._position_name(player["element_type"]),
                team=self._team_name(player["team_id"]),
                price=player["now_cost"] / 10.0,
                xpts_next=est.mean,
                xpts_horizon=horizon.total_mean,
                ci_90=horizon.total_ci_90,
                p_start=pred.p_start,
                expected_minutes=pred.expected_minutes,
                confidence=est.confidence,
                reason="Manually tracked",
            ))

        return WatchlistResult(
            gameweek=gameweek,
            entries=entries,
            total_tracked=len(entries),
        )

    def _position_name(self, element_type: int) -> str:
        return {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}.get(element_type, "UNK")

    def _team_name(self, team_id: int) -> str:
        team = self.db.fetchone("SELECT short_name FROM teams WHERE team_id = ?", (team_id,))
        return team["short_name"] if team else str(team_id)