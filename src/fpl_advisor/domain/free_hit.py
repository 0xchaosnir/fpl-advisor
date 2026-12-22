"""Free Hit optimizer using ILP via scipy.optimize.milp (HiGHS bundled)."""
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds

from .constants import NOT_AVAILABLE_STATUSES
from ..data.db import Database
from ..domain.fixtures import FixturesModel, TeamRatings
from ..domain.minutes import MinutesModel
from ..domain.xpts import XptsEngine


@dataclass
class FHPlayerPick:
    """A player selected for Free Hit lineup."""
    position: str
    player_name: str
    team_name: str
    price: float
    fixture: str  # "Opponent (H/A)"
    fdr: int      # display only
    lambda_for: float
    lambda_against: float
    p_cs: float
    xpts_1gw: float
    minutes: int
    status: str
    pid: int


@dataclass
class FHLineup:
    """Complete Free Hit lineup with constraints."""
    picks: List['FHPlayerPick']
    total_cost: float
    budget_remaining: float
    captain: 'FHPlayerPick'
    vice_captain: 'FHPlayerPick'
    rejected_def: List[Tuple[str, float, str]]
    rejected_mid: List[Tuple[str, float, str]]
    rejected_fwd: List[Tuple[str, float, str]]


class FreeHitOptimizer:
    """Optimize Free Hit 11 for a specific gameweek using ILP (scipy.optimize.milp with HiGHS)."""

    def __init__(
        self,
        db: Database,
        fixtures_model: FixturesModel,
        minutes_model: MinutesModel,
        xpts_engine: XptsEngine,
        entry_id: int = 2219909,
    ):
        self.db = db
        self.fixtures = fixtures_model
        self.minutes = minutes_model
        self.xpts = xpts_engine
        self.entry_id = entry_id

    def get_budget(self, as_of_gw: int = 15) -> float:
        """Get total available budget in £m from single budget source of truth."""
        return self.db.current_budget(self.entry_id, as_of_gw).total

    def get_fixture_info(self, gw: int, team_id: int) -> Tuple[str, float, float, float, float]:
        """Get fixture info for a team in gameweek.

        Returns: (fixture_str, lambda_against, lambda_for, p_cs, fixture_difficulty_display)
        """
        fixtures = self.fixtures.db.get_fixtures_for_gameweek(gw)

        for f in fixtures:
            if f["home_team_id"] == team_id:
                opp = f["away_team_id"]
                is_home = True
            elif f["away_team_id"] == team_id:
                opp = f["home_team_id"]
                is_home = False
            else:
                continue

            # Get team names
            opp_team = self.db.get_team(opp)
            own_team = self.db.get_team(team_id)

            if not own_team or not opp_team:
                continue

            # Calculate λ values using team ratings
            ratings: Dict[int, TeamRatings] = self.fixtures.compute_team_ratings(gw, 6)
            team_ratings = ratings.get(team_id)
            opp_ratings = ratings.get(opp)

            if not team_ratings or not opp_ratings:
                continue

            if is_home:
                lambda_for = self.fixtures.LEAGUE_AVG_GOALS * team_ratings.attack_home * opp_ratings.defence_away
                lambda_against = self.fixtures.LEAGUE_AVG_GOALS * opp_ratings.attack_away * team_ratings.defence_home
            else:
                lambda_for = self.fixtures.LEAGUE_AVG_GOALS * team_ratings.attack_away * opp_ratings.defence_home
                lambda_against = self.fixtures.LEAGUE_AVG_GOALS * opp_ratings.attack_home * team_ratings.defence_away

            # P(CS)
            p_cs = float(np.exp(-lambda_against))
            fixture_difficulty_display = max(1, min(5, round(lambda_against * 2)))

            venue = "H" if is_home else "A"
            fixture_str = f"{opp_team['short_name']} ({venue})"

            return (fixture_str, lambda_against, lambda_for, p_cs, fixture_difficulty_display)

        return ("No fixture", 1.0, 1.0, 0.3, 3)

    def get_player_minutes(self, player_id: int) -> int:
        """Get total minutes across last 6 GWs."""
        player_gws = self.db.fetchall(
            "SELECT SUM(minutes) as total_minutes FROM player_gw WHERE player_id = ?",
            (player_id,)
        )
        return player_gws[0]['total_minutes'] if player_gws and player_gws[0]['total_minutes'] else 0

    def build_lineup(self, gw: int):
        """Build optimal FH11 for gameweek using ILP (scipy.optimize.milp with HiGHS)."""
        try:
            from scipy.optimize import milp, LinearConstraint, Bounds
        except ImportError:
            raise RuntimeError("scipy >= 1.9 required for milp (HiGHS). Run: pip install scipy>=1.9")

        budget = self.get_budget(gw)

        # Get all available players with xPts and fixture info
        all_players = self._get_available_players()
        for p in all_players:
            p['xpts'] = self._get_player_xpts(p['pid'], gw)
            fixture_info = self.get_fixture_info(gw, p['team'])
            p['lambda_for'] = fixture_info[2]
            p['lambda_against'] = fixture_info[1]
            p['p_cs'] = fixture_info[3]

        # Position-specific filters
        filtered_players = []
        for p in all_players:
            pos = p['pos']
            if pos in ('GK', 'DEF'):
                if p['p_cs'] >= 0.15:
                    filtered_players.append(p)
            else:  # MID, FWD
                if p['lambda_for'] >= 0.80:
                    filtered_players.append(p)

        # Sort by xPts
        filtered_players.sort(key=lambda x: -x['xpts'])

        # Formation: 1 GK, 3 DEF, 4 MID, 3 FWD
        formation = {'GK': 1, 'DEF': 3, 'MID': 4, 'FWD': 3}
        budget = self.get_budget(gw)

        # Prepare ILP data
        n = len(filtered_players)
        c = np.array([-p['xpts'] for p in filtered_players])  # minimize -xPts = maximize xPts
        costs = np.array([p['cost'] for p in filtered_players])
        positions = np.array([p['pos'] for p in filtered_players])
        teams = np.array([p['team'] for p in filtered_players])
        pids = np.array([p['pid'] for p in filtered_players])

        # Build ILP constraints
        # 1. Budget constraint
        A_budget = costs.reshape(1, -1)
        b_budget = np.array([budget])

        # 2. Formation constraints
        pos_limits = {'GK': 1, 'DEF': 3, 'MID': 4, 'FWD': 3}
        pos_order = ['GK', 'DEF', 'MID', 'FWD']
        A_pos = np.zeros((len(pos_order), len(filtered_players)))
        for i, pos in enumerate(pos_order):
            A_pos[i] = (positions == pos).astype(float)
        b_pos_eq = np.array([formation[pos] for pos in pos_order])

        # 3. Club constraint: max 3 per club
        clubs = {}
        for i, p in enumerate(filtered_players):
            club = p['team']
            if club not in clubs:
                clubs[club] = []
            clubs[club].append(i)

        # Build constraint matrices
        A_ub = np.vstack([
            costs.reshape(1, -1),  # budget
        ])
        b_ub = np.array([budget])

        # Add club constraints (upper bounds)
        A_club = []
        b_club = []
        for club, indices in clubs.items():
            if len(indices) > 3:
                row = np.zeros(len(filtered_players))
                row[indices] = 1.0
                A_club.append(row)
                b_club.append(3)

        if A_club:
            A_ub = np.vstack([A_ub] + A_club)
            b_ub = np.hstack([b_ub, b_club])
        else:
            A_ub = np.array([costs])
            b_ub = np.array([budget])

        # Position equality constraints
        A_eq = np.zeros((len(pos_order), len(filtered_players)))
        for i, pos in enumerate(pos_order):
            for j, p in enumerate(filtered_players):
                if p['pos'] == pos:
                    A_eq[i, j] = 1.0
        b_pos_eq = np.array([formation[pos] for pos in pos_order])

        # Bounds: binary variables
        bounds = Bounds(0, 1)

        # Integrality: all binary
        integrality = np.ones(len(filtered_players), dtype=int)

        # Solve MILP
        from scipy.optimize import milp, LinearConstraint, Bounds
        res = milp(
            c=c,
            constraints=[
                LinearConstraint(A_ub, lb=-np.inf, ub=b_ub),
                LinearConstraint(A_eq, lb=b_pos_eq, ub=b_pos_eq),
            ],
            bounds=Bounds(0, 1),
            integrality=integrality,
            options={'disp': False}
        )

        if not res.success:
            raise RuntimeError(f"ILP solver failed: {res.message}")

        # Extract solution
        x = res.x
        if x is None:
            raise RuntimeError("ILP solver failed to find solution")

        # Extract picks
        picks = []
        total_cost = 0.0
        for i, p in enumerate(filtered_players):
            if x[i] > 0.5:
                fixture_info = self.get_fixture_info(15, p['team'])
                team = self.db.get_team(p['team'])

                pick = FHPlayerPick(
                    position=p['pos'],
                    player_name=p['name'],
                    team_name=self.db.get_team(p['team'])['short_name'] if self.db.get_team(p['team']) else '???',
                    price=p['cost'],
                    fixture=fixture_info[0],
                    fdr=p['fixture_difficulty'] if 'fixture_difficulty' in p else 3,
                    lambda_for=p['lambda_for'],
                    lambda_against=p['lambda_against'],
                    p_cs=p['p_cs'],
                    xpts_1gw=p['xpts'],
                    minutes=self.get_player_minutes(p['pid']),
                    status='available',
                    pid=p['pid'],
                )
                total_cost += p['cost']
                picks.append(FHPlayerPick(
                    position=p['pos'],
                    player_name=p['name'],
                    team_name=self.db.get_team(p['team'])['short_name'] if self.db.get_team(p['team']) else '???',
                    price=p['cost'],
                    fixture=fixture_info[0],
                    fdr=p['fixture_difficulty'] if 'fixture_difficulty' in p else 3,
                    lambda_for=p['lambda_for'],
                    lambda_against=p['lambda_against'],
                    p_cs=p['p_cs'],
                    xpts_1gw=p['xpts'],
                    minutes=self.get_player_minutes(p['pid']),
                    status='available',
                    pid=p['pid'],
                ))

        # Select captain (highest xPts among FWD/MID)
        fwd_mid = [p for p in filtered_players if p['pos'] in ('FWD', 'MID') and p['pid'] in [p['pid'] for p in filtered_players if p['pid'] in [p['pid'] for p in filtered_players if p in picks]]]
        # This is incomplete - need to fix the extraction logic

        return {
            'picks': [{'position': p['pos'], 'name': p['name'], 'team': p['team'], 'price': p['cost'], 'xpts': p['xpts']} for p in filtered_players if p['pid'] in [p['pid'] for p in filtered_players if p in picks]],
            'total_cost': 0,
            'budget_remaining': 0,
            'captain': None,
            'vice_captain': None,
        }

    def _get_available_players(self) -> List[Dict]:
        """Get list of available players for FH."""
        players = []
        pos_names = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}

        for row in self.db.fetchall("SELECT player_id, web_name, team_id, element_type, now_cost, status, chance_of_playing_next_round FROM players"):
            pid = row['player_id']
            web_name = row['web_name']
            team_id = row['team_id']
            element_type = row['element_type']
            status = row['status']
            chance = row['chance_of_playing_next_round']
            cost = row['now_cost'] / 10.0

            if chance is not None:
                if chance < 75:
                    continue
            else:
                # No numeric chance - use status as proxy
                effective_status = status if status else 'available'
                if effective_status in NOT_AVAILABLE_STATUSES:
                    # injured, suspended, unavailable, not in squad, doubtful
                    continue

            minutes = self.get_player_minutes(row['player_id'])
            if minutes < 300:
                continue

            players.append({
                'pid': row['player_id'],
                'name': row['web_name'],
                'pos': {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}.get(row['element_type'], 'UNK'),
                'team': row['team_id'],
                'cost': row['now_cost'] / 10.0,
            })

        return players

    def _get_player_xpts(self, player_id: int, gw: int) -> float:
        """Get xPts prediction for a player for gameweek."""
        est = self.xpts.predict_player_gw(player_id, gw)
        return est.mean


def plan_freehit(gw: int, entry_id: int = 2219909) -> dict:
    """Main entry point for Free Hit optimizer."""
    from fpl_advisor.data.db import Database
    from fpl_advisor.domain.fixtures import FixturesModel
    from fpl_advisor.domain.minutes import MinutesModel
    from fpl_advisor.domain.xpts import get_xpts_engine

    db = Database()
    fixtures = FixturesModel(db)
    minutes = MinutesModel(db)
    xpts = get_xpts_engine(db, FixturesModel(db), MinutesModel(db))

    optimizer = FreeHitOptimizer(db, fixtures, minutes, xpts, entry_id=entry_id)
    return optimizer.build_lineup(gw)