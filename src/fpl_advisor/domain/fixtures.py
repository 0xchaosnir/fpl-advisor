"""Fixtures model - team attack/defence ratings from rolling xG."""
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np

from .rules import get_rules_engine
from ..data.db import Database


@dataclass
class TeamRatings:
    """Attack/defence ratings for a team."""
    team_id: int
    attack_home: float
    attack_away: float
    defence_home: float
    defence_away: float
    overall_strength: float
    sample_gws: int
    low_confidence: bool = False


class FixturesModel:
    """
    Compute team attack/defence ratings from rolling xG data.

    Uses per-player expected_goals/expected_goals_conceded aggregated by team per GW,
    then applies rolling window with exponential decay, shrunk toward FPL strength.
    """

    def __init__(self, db: Database, rules_engine=None):
        self.db = db
        self.rules = rules_engine or get_rules_engine()
        self._ratings_cache: Optional[Dict[int, TeamRatings]] = None

    def compute_team_ratings(self, current_gw: int, lookback: int = 6) -> Dict[int, TeamRatings]:
        """Compute team ratings using rolling xG from last N GWs."""
        if self._ratings_cache is not None:
            return self._ratings_cache

        # Get all teams
        teams = self.db.fetchall("SELECT team_id FROM teams")
        team_ids = [t["team_id"] for t in teams]

        # Aggregate xG by team per GW
        team_gw_xg = {tid: {"for_home": [], "for_away": [], "against_home": [], "against_away": []}
                      for tid in team_ids}

        # Get fixtures for completed GWs
        for gw in range(1, current_gw):
            fixtures = self.db.get_fixtures_for_gameweek(gw)
            if not fixtures:
                continue

            for f in fixtures:
                if not f.get("finished"):
                    continue

                home_id = f["home_team_id"]
                away_id = f["away_team_id"]

                # Get xG from player data
                home_xg = self._get_team_xg_for_fixture(home_id, f["fixture_id"], True)
                away_xg = self._get_team_xg_for_fixture(away_id, f["fixture_id"], False)

                team_gw_xg[home_id]["for_home"].append(home_xg)
                team_gw_xg[home_id]["against_home"].append(away_xg)
                team_gw_xg[away_id]["for_away"].append(away_xg)
                team_gw_xg[away_id]["against_away"].append(home_xg)

        # Compute rolling weighted averages
        ratings = {}
        for tid in team_ids:
            data = team_gw_xg[tid]
            ratings[tid] = self._compute_team_rating(tid, data, lookback)

        self._ratings_cache = ratings
        return ratings

    def _get_team_xg_for_fixture(self, team_id: int, fixture_id: int, is_home: bool) -> float:
        """Sum expected_goals for all players of a team in a fixture."""
        players = self.db.fetchall(
            """SELECT pg.expected_goals FROM player_gw pg
               JOIN my_picks mp ON pg.player_id = mp.player_id AND pg.gameweek = mp.gameweek
               WHERE pg.fixture_id = ? AND EXISTS (
                   SELECT 1 FROM players p WHERE p.player_id = pg.player_id AND p.team_id = ?
               )""",
            (fixture_id, team_id)
        )
        return sum(p["expected_goals"] for p in players if p.get("expected_goals") is not None)

    def _compute_team_rating(self, team_id: int, data: Dict, lookback: int) -> TeamRatings:
        """Compute weighted rolling average for team."""
        # Get FPL strength as prior
        team = self.db.get_team(team_id)
        fpl_attack = (team.get("strength_attack_home", 1000) + team.get("strength_attack_away", 1000)) / 2000.0 if team else 1.0
        fpl_defence = (team.get("strength_defence_home", 1000) + team.get("strength_defence_away", 1000)) / 2000.0 if team else 1.0

        def weighted_avg(values: List[float], home: bool) -> float:
            if not values:
                return 1.0
            # Use last 'lookback' values with exponential decay (half-life 3 GWs)
            recent = values[-lookback:]
            weights = np.exp(np.linspace(-np.log(2) * len(recent) / 3, 0, len(recent)))
            weights = weights / weights.sum()
            return np.average(recent, weights=weights)

        # Attack
        attack_home = weighted_avg(data["for_home"], True)
        attack_away = weighted_avg(data["for_away"], False)

        # Defence (lower is better, so we use goals/xG against)
        defence_home = weighted_avg(data["against_home"], True)
        defence_away = weighted_avg(data["against_away"], False)

        # Shrink toward FPL strength
        shrink = 0.3
        attack_home = attack_home * (1 - shrink) + fpl_attack * shrink
        attack_away = attack_away * (1 - shrink) + fpl_attack * shrink
        defence_home = defence_home * (1 - shrink) + fpl_defence * shrink
        defence_away = defence_away * (1 - shrink) + fpl_defence * shrink

        total_gws = sum(len(v) for v in data.values())
        low_conf = total_gws < lookback

        return TeamRatings(
            team_id=team_id,
            attack_home=attack_home,
            attack_away=attack_away,
            defence_home=defence_home,
            defence_away=defence_away,
            overall_strength=(attack_home + attack_away + defence_home + defence_away) / 4,
            sample_gws=total_gws,
            low_confidence=low_conf,
        )

    def expected_goals(self, home_id: int, away_id: int) -> tuple[float, float]:
        """Expected goals for home and away team."""
        ratings = self.compute_team_ratings(38)  # Use all available
        home = ratings.get(home_id)
        away = ratings.get(away_id)

        if not home or not away:
            return 1.5, 1.0  # defaults

        # Home expected = home attack * away defence
        home_xg = home.attack_home * away.defence_away
        away_xg = away.attack_away * home.defence_home

        return home_xg, away_xg

    def clean_sheet_probability(self, team_id: int, opponent_id: int, is_home: bool) -> float:
        """Poisson clean sheet probability."""
        ratings = self.compute_team_ratings(38)
        team = ratings.get(team_id)
        opp = ratings.get(opponent_id)

        if not team or not opp:
            return 0.3  # default

        if is_home:
            xg_against = opp.attack_away * team.defence_home
        else:
            xg_against = opp.attack_home * team.defence_away

        # Poisson P(0 goals) = exp(-lambda)
        return float(np.exp(-xg_against))

    def clear_cache(self):
        """Clear cached ratings."""
        self._ratings_cache = None


def get_fixtures_model(db: Database) -> FixturesModel:
    """Get fixtures model instance."""
    return FixturesModel(db)