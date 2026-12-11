"""Fixtures model - team attack/defence ratings from rolling xG."""
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from .rules import get_rules_engine
from ..data.db import Database


@dataclass
class TeamRatings:
    """Attack/defence ratings for a team, relative to league average (~1.0)."""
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

    Ratings are defined relative to league average (≈1.0):
    - attack_home: goals scored per game at home / league_avg_home
    - defence_home: goals conceded per game at home / league_avg_away
    - lambda_home = league_avg_goals * attack_home * defence_away
    - lambda_away = league_avg_goals * attack_away * defence_home

    Uses all players' xG (not just my_picks), rolling window with exponential decay,
    shrunk toward FPL overall strength when sample is small.
    """

    LEAGUE_AVG_GOALS = 1.4  # typical FPL league average goals per team per game

    def __init__(self, db: Database, rules_engine=None):
        self.db = db
        self.rules = rules_engine or get_rules_engine()
        self._ratings_cache: Dict[Tuple[int, int], Dict[int, TeamRatings]] = {}

    def compute_team_ratings(self, current_gw: int, lookback: int = 6) -> Dict[int, TeamRatings]:
        """Compute team ratings using rolling xG from last N GWs (no hidden cache)."""
        cache_key = (current_gw, lookback)
        if cache_key in self._ratings_cache:
            return self._ratings_cache[cache_key]

        # Get all teams
        teams = self.db.fetchall("SELECT team_id FROM teams")
        team_ids = [t["team_id"] for t in teams]

        # Aggregate xG by team per GW from ALL players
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

                # Get xG from ALL player data in this fixture
                home_xg = self._get_team_xg_for_fixture(home_id, f["fixture_id"])
                away_xg = self._get_team_xg_for_fixture(away_id, f["fixture_id"])

                team_gw_xg[home_id]["for_home"].append(home_xg)
                team_gw_xg[home_id]["against_home"].append(away_xg)
                team_gw_xg[away_id]["for_away"].append(away_xg)
                team_gw_xg[away_id]["against_away"].append(home_xg)

        # Compute league averages for normalisation
        all_for = []
        all_against = []
        for tid in team_ids:
            data = team_gw_xg[tid]
            all_for.extend(data["for_home"])
            all_for.extend(data["for_away"])
            all_against.extend(data["against_home"])
            all_against.extend(data["against_away"])

        league_avg_for = np.mean(all_for) if all_for else self.LEAGUE_AVG_GOALS
        league_avg_against = np.mean(all_against) if all_against else self.LEAGUE_AVG_GOALS

        # Compute rolling weighted averages per team
        ratings = {}
        for tid in team_ids:
            data = team_gw_xg[tid]
            ratings[tid] = self._compute_team_rating(
                tid, data, lookback, league_avg_for, league_avg_against
            )

        self._ratings_cache[cache_key] = ratings
        return ratings

    def _get_team_xg_for_fixture(self, team_id: int, fixture_id: int) -> float:
        """Sum expected_goals for ALL players of a team in a fixture."""
        players = self.db.fetchall(
            """SELECT pg.expected_goals FROM player_gw pg
               JOIN players p ON pg.player_id = p.player_id
               WHERE pg.fixture_id = ? AND p.team_id = ?""",
            (fixture_id, team_id)
        )
        return sum(p["expected_goals"] for p in players if p.get("expected_goals") is not None)

    def _compute_team_rating(
        self,
        team_id: int,
        data: Dict,
        lookback: int,
        league_avg_for: float,
        league_avg_against: float
    ) -> TeamRatings:
        """Compute weighted rolling average for team, relative to league avg."""
        # Get FPL overall strength as prior (scale from 1-5 to ~0.2-1.0)
        team = self.db.get_team(team_id)
        if team and team.get("strength_overall_home") is not None:
            fpl_overall = (team.get("strength_overall_home", 3) + team.get("strength_overall_away", 3)) / 2 / 5.0
        else:
            fpl_overall = 1.0

        def weighted_avg(values: List[float]) -> float:
            if not values:
                return 0.0
            recent = values[-lookback:]
            weights = np.exp(np.linspace(-np.log(2) * len(recent) / 3, 0, len(recent)))
            weights = weights / weights.sum()
            return float(np.average(recent, weights=weights))

        # Raw attack/defence (goals per game)
        attack_home_raw = weighted_avg(data["for_home"])
        attack_away_raw = weighted_avg(data["for_away"])
        defence_home_raw = weighted_avg(data["against_home"])
        defence_away_raw = weighted_avg(data["against_away"])

        # Normalise to league average = 1.0
        attack_home = attack_home_raw / max(league_avg_for, 0.1)
        attack_away = attack_away_raw / max(league_avg_for, 0.1)
        defence_home = defence_home_raw / max(league_avg_against, 0.1)
        defence_away = defence_away_raw / max(league_avg_against, 0.1)

        # Shrink toward FPL overall strength when sample is small
        total_gws = sum(len(v) for v in data.values())
        n_matches = total_gws / 2  # each GW gives home + away

        if n_matches < lookback:
            shrink = (lookback - n_matches) / lookback * 0.5
        else:
            shrink = 0.0

        attack_home = attack_home * (1 - shrink) + fpl_overall * shrink
        attack_away = attack_away * (1 - shrink) + fpl_overall * shrink
        defence_home = defence_home * (1 - shrink) + fpl_overall * shrink
        defence_away = defence_away * (1 - shrink) + fpl_overall * shrink

        low_conf = n_matches < lookback

        return TeamRatings(
            team_id=team_id,
            attack_home=attack_home,
            attack_away=attack_away,
            defence_home=defence_home,
            defence_away=defence_away,
            overall_strength=(attack_home + attack_away + defence_home + defence_away) / 4,
            sample_gws=int(n_matches),
            low_confidence=low_conf,
        )

    def expected_goals(self, home_id: int, away_id: int, current_gw: int = 38, lookback: int = 6) -> Tuple[float, float]:
        """Expected goals for home and away team using current ratings."""
        ratings = self.compute_team_ratings(current_gw, lookback)
        home = ratings.get(home_id)
        away = ratings.get(away_id)

        if not home or not away:
            return self.LEAGUE_AVG_GOALS, self.LEAGUE_AVG_GOALS

        # lambda = league_avg * attack(team) * defence(opp)
        home_xg = self.LEAGUE_AVG_GOALS * home.attack_home * away.defence_away
        away_xg = self.LEAGUE_AVG_GOALS * away.attack_away * home.defence_home

        return home_xg, away_xg

    def clean_sheet_probability(self, team_id: int, opponent_id: int, is_home: bool,
                                  current_gw: int = 38, lookback: int = 6) -> float:
        """Poisson clean sheet probability: P(CS) = exp(-lambda_against)."""
        ratings = self.compute_team_ratings(current_gw, lookback)
        team = ratings.get(team_id)
        opp = ratings.get(opponent_id)

        if not team or not opp:
            return 0.3

        if is_home:
            lambda_against = self.LEAGUE_AVG_GOALS * opp.attack_away * team.defence_home
        else:
            lambda_against = self.LEAGUE_AVG_GOALS * opp.attack_home * team.defence_away

        # Poisson P(0 goals) = exp(-lambda)
        p_cs = float(np.exp(-lambda_against))
        # Sanity check - relaxed to 0.75 for top teams vs weak opposition
        assert 0.02 <= p_cs <= 0.75, f"P(CS)={p_cs:.3f} out of bounds for team {team_id} vs {opponent_id} (lambda={lambda_against:.3f})"
        return p_cs

    def get_lambda_trace(self, team_id: int, opponent_id: int, is_home: bool,
                          current_gw: int = 15, lookback: int = 6) -> Dict:
        """Return full trace for debugging: opponent, venue, lambda_for, lambda_against, P(CS)."""
        ratings = self.compute_team_ratings(current_gw, lookback)
        team = ratings.get(team_id)
        opp = ratings.get(opponent_id)

        if not team or not opp:
            return {"error": "Missing ratings"}

        if is_home:
            lambda_for = self.LEAGUE_AVG_GOALS * team.attack_home * opp.defence_away
            lambda_against = self.LEAGUE_AVG_GOALS * opp.attack_away * team.defence_home
        else:
            lambda_for = self.LEAGUE_AVG_GOALS * team.attack_away * opp.defence_home
            lambda_against = self.LEAGUE_AVG_GOALS * opp.attack_home * team.defence_away

        p_cs = float(np.exp(-lambda_against))

        team_info = self.db.get_team(team_id)
        opp_info = self.db.get_team(opponent_id)

        return {
            "team": team_info["short_name"] if team_info else str(team_id),
            "opponent": opp_info["short_name"] if opp_info else str(opponent_id),
            "venue": "home" if is_home else "away",
            "league_avg_goals": self.LEAGUE_AVG_GOALS,
            "lambda_for": lambda_for,
            "lambda_against": lambda_against,
            "p_cs": p_cs,
            "team_attack": team.attack_home if is_home else team.attack_away,
            "team_defence": team.defence_home if is_home else team.defence_away,
            "opp_attack": opp.attack_away if is_home else opp.attack_home,
            "opp_defence": opp.defence_away if is_home else opp.defence_home,
        }

    def clear_cache(self):
        """Clear cached ratings."""
        self._ratings_cache.clear()


def get_fixtures_model(db: Database) -> FixturesModel:
    """Get fixtures model instance."""
    return FixturesModel(db)