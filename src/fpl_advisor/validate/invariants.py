"""Data invariant validation."""
from typing import Dict, List, Optional, Set

from fpl_advisor.data.db import Database
from fpl_advisor.errors import FixtureError, SquadError, ValidationError
from fpl_advisor.logging import get_logger


def assert_gw_complete(db: Database, gw: int) -> None:
    """Refuse to plan on a gameweek whose fixtures are incomplete.

    Requires exactly 20 distinct teams across home∪away, with every team
    appearing exactly once (home XOR away, never twice on either side).
    A normal GW has 10 home teams and 10 disjoint away teams; partial
    imports and duplicate appearances fail.

    Raises:
        RuntimeError: with actual counts if the gameweek is incomplete.
    """
    rows = db.fetchall(
        "SELECT home_team_id, away_team_id FROM fixtures WHERE gameweek = ?",
        (gw,),
    )
    home_ids = [r["home_team_id"] for r in rows]
    away_ids = [r["away_team_id"] for r in rows]
    home_set = set(home_ids)
    away_set = set(away_ids)
    n_teams = len(home_set | away_set)
    n_home = len(home_set)
    n_away = len(away_set)
    teams_twice = (
        (len(away_ids) != len(away_set))
        or (len(home_ids) != len(home_set))
        or bool(home_set & away_set)
    )

    if n_teams != 20 or teams_twice:
        raise RuntimeError(
            f"GW{gw} fixtures incomplete: {n_teams} distinct teams, "
            f"{n_home} home / {n_away} away. Refusing to plan on partial data."
        )

logger = get_logger(__name__)


class InvariantValidator:
    """Validate data invariants."""

    def __init__(self, db: Database):
        self.db = db

    def validate_fixtures(self) -> List[str]:
        """Validate fixture invariants."""
        warnings = []

        # Check: exactly one home and one away team per fixture
        fixtures = self.db.fetchall("SELECT * FROM fixtures")
        for f in fixtures:
            if f["home_team_id"] == f["away_team_id"]:
                raise FixtureError(f"Fixture {f['fixture_id']}: home and away team are the same")

        # Check: a team has at most one league fixture per GW unless genuine double
        team_gw_counts: Dict[tuple, int] = {}
        for f in fixtures:
            key = (f["gameweek"], f["home_team_id"])
            team_gw_counts[key] = team_gw_counts.get(key, 0) + 1
            key = (f["gameweek"], f["away_team_id"])
            team_gw_counts[key] = team_gw_counts.get(key, 0) + 1

        for (gw, team_id), count in team_gw_counts.items():
            if count > 1:
                # Check if it's a genuine double (two different opponents)
                fixtures_for_team = [
                    f for f in fixtures
                    if f["gameweek"] == gw and (f["home_team_id"] == team_id or f["away_team_id"] == team_id)
                ]
                opponents = set()
                for f in fixtures_for_team:
                    opp = f["away_team_id"] if f["home_team_id"] == team_id else f["home_team_id"]
                    opponents.add(opp)
                if len(opponents) == 1:
                    raise FixtureError(
                        f"Team {team_id} in GW {gw} has {count} fixtures vs same opponent {opponents}"
                    )
                warnings.append(f"Team {team_id} in GW {gw} has double gameweek vs {opponents}")

        # Check: both sides agree on opponent and GW
        # This is implicit in the fixture table structure

        logger.info("Fixture validation passed", fixtures=len(fixtures), warnings=len(warnings))
        return warnings

    def validate_squad(self, gameweek: int) -> List[str]:
        """Validate squad for a gameweek."""
        warnings = []

        picks = self.db.get_my_picks(gameweek)
        if not picks:
            raise SquadError(f"No picks found for GW {gameweek}")

        # Check: 15 players
        if len(picks) != 15:
            raise SquadError(f"Expected 15 picks for GW {gameweek}, got {len(picks)}")

        # Check: unique players
        player_ids = [p["player_id"] for p in picks]
        if len(set(player_ids)) != 15:
            raise SquadError(f"Duplicate players in GW {gameweek} squad")

        # Check: valid positions and formation
        # Position 1-11 are starters, 12-15 are bench
        starters = [p for p in picks if p["slot"] <= 11]
        bench = [p for p in picks if p["slot"] > 11]

        # Get player details
        player_details = {}
        for pid in player_ids:
            player = self.db.get_player(pid)
            if not player:
                raise SquadError(f"Player {pid} not found in database")
            player_details[pid] = player

        # Count positions
        pos_counts = {1: 0, 2: 0, 3: 0, 4: 0}  # GK, DEF, MID, FWD
        for p in starters:
            pos = player_details[p["player_id"]]["element_type"]
            pos_counts[pos] = pos_counts.get(pos, 0) + 1

        # Check formation constraints
        rules = self._get_squad_rules()
        min_gk = rules["formation_min"]["gk"]
        min_def = rules["formation_min"]["def"]
        min_mid = rules["formation_min"]["mid"]
        min_fwd = rules["formation_min"]["fwd"]

        if pos_counts.get(1, 0) < min_gk:
            raise SquadError(f"GW {gameweek}: need at least {min_gk} GK, have {pos_counts.get(1, 0)}")
        if pos_counts.get(2, 0) < min_def:
            raise SquadError(f"GW {gameweek}: need at least {min_def} DEF, have {pos_counts.get(2, 0)}")
        if pos_counts.get(3, 0) < min_mid:
            raise SquadError(f"GW {gameweek}: need at least {min_mid} MID, have {pos_counts.get(3, 0)}")
        if pos_counts.get(4, 0) < min_fwd:
            raise SquadError(f"GW {gameweek}: need at least {min_fwd} FWD, have {pos_counts.get(4, 0)}")

        # Check club limit
        club_counts: Dict[int, int] = {}
        for p in picks:
            team_id = player_details[p["player_id"]]["team_id"]
            club_counts[team_id] = club_counts.get(team_id, 0) + 1

        max_per_club = rules["max_per_club"]
        for team_id, count in club_counts.items():
            if count > max_per_club:
                raise SquadError(f"GW {gameweek}: club limit exceeded for team {team_id}: {count} > {max_per_club}")

        # Check cost consistency with entry_history.value
        my_gw = self.db.get_my_gw(gameweek)
        if my_gw:
            total_cost = sum(player_details[p["player_id"]]["now_cost"] for p in picks)
            if total_cost != my_gw["value"]:
                warnings.append(
                    f"Squad cost {total_cost} != entry_history.value {my_gw['value']} for GW {gameweek}"
                )

        logger.info("Squad validation passed", gameweek=gameweek, warnings=len(warnings))
        return warnings

    def _get_squad_rules(self) -> Dict:
        """Get squad rules from config."""
        from fpl_advisor.config import get_rules
        rules = get_rules()
        return {
            "max_per_club": rules.squad["max_per_club"],
            "formation_min": rules.squad["formation_min"],
            "formation_max": rules.squad["formation_max"],
        }