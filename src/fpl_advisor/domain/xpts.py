"""Expected points (xPts) model with backtesting."""
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy import stats

from .fixtures import FixturesModel
from .minutes import MinutesModel
from .rules import get_rules_engine
from ..data.db import Database


@dataclass
class PointEstimate:
    """Expected points estimate with confidence interval."""
    mean: float
    ci_90: Tuple[float, float]
    components: Dict[str, float]
    method_version: str
    confidence: str = "medium"


@dataclass
class PlayerXpts:
    """xPts for a player over a horizon."""
    player_id: int
    gameweek: int
    estimates: List[PointEstimate]  # one per GW in horizon
    total_mean: float
    total_ci_90: Tuple[float, float]


class XptsEngine:
    """
    Expected points model.

    Components:
    - Appearance (1pt <60min, 2pt >=60min)
    - Goals (decayed per-90 rate * expected minutes * opponent factor)
    - Assists (decayed per-90 rate * expected minutes * opponent factor)
    - Clean sheets (probability * points)
    - Goals conceded (expected goals against * penalty rate)
    - Saves (per 3 saves = 1pt)
    - Bonus (empirical by position)
    - Cards (yellow/red card rates)
    - DEFCON (probability of reaching threshold * points)

    Uses ~6 GW lookback with exponential decay (half-life 3 GWs).
    Shrinks toward position mean for small samples.
    """

    def __init__(
        self,
        db: Database,
        fixtures_model: FixturesModel,
        minutes_model: MinutesModel,
        rules_engine=None,
        lookback_gws: int = 6,
        decay_half_life: float = 3.0,
        horizon_gws: int = 5,
        backtest_mode: bool = False,
    ):
        self.db = db
        self.fixtures = fixtures_model
        self.minutes = minutes_model
        self.rules = rules_engine or get_rules_engine()
        self.lookback = lookback_gws
        self.decay_half_life = decay_half_life
        self.horizon = horizon_gws
        self.backtest_mode = backtest_mode

        # Position averages for shrinkage (cached per GW)
        self._pos_avg_rates_by_gw = {}

    def _compute_position_averages(self, current_gw: int):
        """Compute position-level average rates for shrinkage."""
        if current_gw in self._pos_avg_rates_by_gw:
            return

        rates_by_etype = {}

        for etype in [1, 2, 3, 4]:
            players = self.db.fetchall(
                """SELECT pg.player_id, pg.minutes, pg.goals, pg.assists,
                          pg.clean_sheets, pg.saves, pg.bonus, pg.bps,
                          pg.goals_conceded, pg.yellow_cards, pg.red_cards,
                          pg.defensive_contribution
                   FROM player_gw pg
                   JOIN players p ON pg.player_id = p.player_id
                   WHERE p.element_type = ? AND pg.gameweek < ? AND pg.gameweek >= ?""",
                (etype, current_gw, max(1, current_gw - self.lookback))
            )

            if not players:
                rates_by_etype[etype] = {
                    "goals_per_90": 0.0,
                    "assists_per_90": 0.0,
                    "cs_rate": 0.3,
                    "saves_per_90": 0.0,
                    "bonus_rate": 0.1,
                    "yellow_rate": 0.1,
                    "red_rate": 0.01,
                    "defcon_rate": 0.05,
                }
                continue

            # Compute per-90 rates
            rates = {"goals": [], "assists": [], "cs": [], "saves": [],
                     "bonus": [], "yellow": [], "red": [], "defcon": []}

            for pl in players:
                mins = pl["minutes"]
                if mins <= 0:
                    continue
                factor = 90.0 / mins
                rates["goals"].append(pl.get("expected_goals", pl.get("goals", 0)) * factor)
                rates["assists"].append(pl.get("expected_assists", pl.get("assists", 0)) * factor)
                rates["cs"].append(1.0 if pl["clean_sheets"] else 0.0)
                rates["saves"].append(pl["saves"] * factor)
                rates["bonus"].append(pl["bonus"] / 3.0)  # normalize
                rates["yellow"].append(pl.get("yellow_cards", 0) * factor)
                rates["red"].append(pl.get("red_cards", 0) * factor)
                defcon_pts = 1.0 if pl.get("defensive_contribution", 0) >= 10 else 0.0
                rates["defcon"].append(defcon_pts)

            rates_by_etype[etype] = {k: np.mean(v) if v else 0.0 for k, v in rates.items()}

        self._pos_avg_rates_by_gw[current_gw] = rates_by_etype

    def _get_player_recent_stats(self, player_id: int, current_gw: int) -> List[Dict]:
        """Get recent GW stats for a player."""
        recent_gws = list(range(max(1, current_gw - self.lookback), current_gw))
        stats = []
        for gw in recent_gws:
            s = self.db.get_player_gw(player_id, gw)
            if s:
                stats.append(s)
        return stats

    def _compute_decayed_rates(self, player_id: int, current_gw: int) -> Dict[str, float]:
        """Compute decayed per-90 rates from recent stats."""
        stats = self._get_player_recent_stats(player_id, current_gw)
        if not stats:
            return {}

        player = self.db.get_player(player_id)
        etype = player["element_type"] if player else 3

        # Weights: exponential decay, heaviest on most recent
        weights = np.exp(np.linspace(-np.log(2) * len(stats) / self.decay_half_life, 0, len(stats)))
        weights = weights / weights.sum()

        rates = {"goals": 0.0, "assists": 0.0, "cs": 0.0, "saves": 0.0,
                 "bonus": 0.0, "yellow": 0.0, "red": 0.0, "defcon": 0.0}

        total_weighted_mins = 0.0
        for s, w in zip(stats, weights):
            mins = s.get("minutes", 0)
            if mins <= 0:
                continue
            factor = 90.0 / mins
            rates["goals"] += s.get("expected_goals", s.get("goals", 0)) * factor * w
            rates["assists"] += s.get("expected_assists", s.get("assists", 0)) * factor * w
            rates["cs"] += (1.0 if s.get("clean_sheets", 0) else 0.0) * w
            rates["saves"] += s.get("saves", 0) * factor * w
            rates["bonus"] += s.get("bonus", 0) / 3.0 * w
            yellow_per_90 = s.get("yellow_cards", 0) * factor
            rates["yellow"] += min(yellow_per_90, 1.0) * w
            red_per_90 = s.get("red_cards", 0) * factor
            rates["red"] += min(red_per_90, 1.0) * w
            defcon = 1.0 if s.get("defensive_contribution", 0) >= 10 else 0.0
            rates["defcon"] += defcon * w
            total_weighted_mins += mins * w

        # Shrink toward position average
        pos_avg = self._pos_avg_rates_by_gw.get(current_gw, {}).get(etype, {})
        n_gws = len([s for s in stats if s.get("minutes", 0) > 0])
        if n_gws < self.lookback:
            shrink = (self.lookback - n_gws) / self.lookback * 0.5
            for k in rates:
                if k in pos_avg:
                    rates[k] = rates[k] * (1 - shrink) + pos_avg[k] * shrink

        return rates

    def _opponent_factor(self, team_id: int, opponent_id: int, is_home: bool, current_gw: int) -> float:
        """Opponent adjustment factor based on expected goals.

        Returns lambda_for / league_avg = attack_rating * defence_rating (not division!).
        """
        ratings = self.fixtures.compute_team_ratings(current_gw, self.lookback)
        team = ratings.get(team_id)
        opp = ratings.get(opponent_id)
        if not team or not opp:
            return 1.0

        if is_home:
            rel_attack = team.attack_home * opp.defence_away
        else:
            rel_attack = team.attack_away * opp.defence_home

        return float(np.clip(rel_attack, 0.5, 2.0))

    def _simulate_points(self, player_id: int, gw: int, n_sim: int = 1000, backtest_mode: bool = False) -> np.ndarray:
        """Simulate points distribution using compound Poisson-Gamma."""
        np.random.seed(gw * 1000 + player_id)

        player = self.db.get_player(player_id)
        if not player:
            return np.zeros(n_sim)

        etype = player["element_type"]
        team_id = player["team_id"]

        # Get fixture
        fixtures = self.fixtures.db.get_fixtures_for_gameweek(gw)
        fixture = None
        is_home = True
        for f in fixtures:
            if f["home_team_id"] == team_id:
                fixture = f
                is_home = True
                opp_id = f["away_team_id"]
                break
            elif f["away_team_id"] == team_id:
                fixture = f
                is_home = False
                opp_id = f["home_team_id"]
                break

        if not fixture:
            return np.zeros(n_sim)

        # Get minutes prediction
        mins_pred = self.minutes.predict(player_id, gw, backtest_mode=backtest_mode)
        p_start = mins_pred.p_start
        exp_mins = mins_pred.expected_minutes

        # Get rates
        rates = self._compute_decayed_rates(player_id, gw)
        opp_factor = self._opponent_factor(team_id, opp_id, is_home, gw)

        # Simulate
        points = np.zeros(n_sim)

        # Appearance
        starts = np.random.binomial(1, p_start, n_sim)
        app_points = np.where(
            np.random.exponential(exp_mins, n_sim) >= 60,
            self.rules.scoring.appearance_60_plus,
            self.rules.scoring.appearance_under_60
        ) * starts

        # Goals
        goals_rate = rates.get("goals", 0) * opp_factor * (exp_mins / 90.0)
        goals = np.random.poisson(goals_rate * p_start, n_sim)
        goal_pts = goals * self.rules.goal_points(etype)

        # Assists
        ast_rate = rates.get("assists", 0) * opp_factor * (exp_mins / 90.0)
        assists = np.random.poisson(ast_rate * p_start, n_sim)
        ast_pts = assists * self.rules.scoring.assist

        # Clean sheets
        cs_prob = self.fixtures.clean_sheet_probability(team_id, opp_id, is_home, gw, self.lookback)
        cs = np.random.binomial(1, cs_prob * p_start, n_sim)
        cs_pts = cs * self.rules.clean_sheet_points(etype)

        # Goals conceded - use actual expected goals against
        home_xg, away_xg = self.fixtures.expected_goals(
            team_id, opp_id, gw, self.lookback
        ) if is_home else self.fixtures.expected_goals(
            opp_id, team_id, gw, self.lookback
        )
        xg_against = away_xg if is_home else home_xg
        gc = np.random.poisson(xg_against, n_sim) * starts
        gc_pts = gc * self.rules.goals_conceded_penalty(etype, 2)  # per 2 goals

        # Saves
        saves_rate = rates.get("saves", 0) * (exp_mins / 90.0)
        saves = np.random.poisson(saves_rate * p_start, n_sim)
        sv_pts = (saves // 3) * self.rules.scoring.saves_per_3

        # Bonus (simplified)
        bonus_prob = rates.get("bonus", 0.1)
        bonus = np.random.binomial(1, bonus_prob * p_start, n_sim)
        b_pts = bonus * 2  # average bonus

        # Cards
        yellow = np.random.binomial(1, rates.get("yellow", 0.1) * p_start, n_sim)
        red = np.random.binomial(1, rates.get("red", 0.01) * p_start, n_sim)
        card_pts = yellow * self.rules.scoring.yellow_card + red * self.rules.scoring.red_card

        # DEFCON
        defcon_prob = rates.get("defcon", 0.05)
        defcon = np.random.binomial(1, defcon_prob * p_start, n_sim)
        dc_pts = defcon * self.rules.scoring.defcon_points

        points = (app_points + goal_pts + ast_pts + cs_pts + gc_pts +
                  sv_pts + b_pts + card_pts + dc_pts)

        return points

    def predict_player_gw(self, player_id: int, gw: int) -> PointEstimate:
        """Predict xPts for a player in a single gameweek."""
        player = self.db.get_player(player_id)
        if not player:
            return PointEstimate(0, (0, 0), {}, "xpts-v1", "low")

        etype = player["element_type"]
        team_id = player["team_id"]

        # Get fixture
        fixtures = self.fixtures.db.get_fixtures_for_gameweek(gw)
        fixture = None
        is_home = True
        for f in fixtures:
            if f["home_team_id"] == team_id:
                fixture = f
                is_home = True
                opp_id = f["away_team_id"]
                break
            elif f["away_team_id"] == team_id:
                fixture = f
                is_home = False
                opp_id = f["home_team_id"]
                break

        if not fixture:
            return PointEstimate(0, (0, 0), {}, "xpts-v1", "low")

        # Get minutes prediction
        mins_pred = self.minutes.predict(player_id, gw, backtest_mode=self.backtest_mode)
        p_start = mins_pred.p_start
        exp_mins = mins_pred.expected_minutes

        # Get rates
        rates = self._compute_decayed_rates(player_id, gw)
        opp_factor = self._opponent_factor(team_id, opp_id, is_home, gw)

        # Compute expected points components
        rules = self.rules

        # Appearance: if expected minutes >= 60, assume 60+ mins when starting
        if exp_mins >= 60:
            exp_app = p_start * rules.scoring.appearance_60_plus
        else:
            exp_app = p_start * rules.scoring.appearance_under_60

        # Goals
        goals_rate = rates.get("goals", 0) * opp_factor * (exp_mins / 90.0)
        exp_goals = goals_rate * p_start * rules.goal_points(etype)

        # Assists
        ast_rate = rates.get("assists", 0) * opp_factor * (exp_mins / 90.0)
        exp_ast = ast_rate * p_start * rules.scoring.assist

        # Clean sheets
        cs_prob = self.fixtures.clean_sheet_probability(team_id, opp_id, is_home, gw, self.lookback)
        exp_cs = cs_prob * p_start * rules.clean_sheet_points(etype)

        # Goals conceded - use actual expected goals against
        home_xg, away_xg = self.fixtures.expected_goals(
            team_id, opp_id, gw, self.lookback
        ) if is_home else self.fixtures.expected_goals(
            opp_id, team_id, gw, self.lookback
        )
        xg_against = away_xg if is_home else home_xg
        exp_gc = (xg_against / 2) * p_start * rules.scoring.goals_conceded_gk_def if etype in (1, 2) else 0

        # Saves
        saves_rate = rates.get("saves", 0) * (exp_mins / 90.0)
        exp_sv = (saves_rate / 3) * p_start * rules.scoring.saves_per_3

        # Bonus (expected)
        exp_bonus = rates.get("bonus", 0.1) * p_start * 2

        # Cards
        exp_yellow = rates.get("yellow", 0.1) * p_start * rules.scoring.yellow_card
        exp_red = rates.get("red", 0.01) * p_start * rules.scoring.red_card

        # DEFCON
        exp_defcon = rates.get("defcon", 0.05) * p_start * rules.scoring.defcon_points

        components = {
            "appearance": exp_app,
            "goals": exp_goals,
            "assists": exp_ast,
            "clean_sheets": exp_cs,
            "goals_conceded": exp_gc,
            "saves": exp_sv,
            "bonus": exp_bonus,
            "cards": exp_yellow + exp_red,
            "defcon": exp_defcon,
        }

        mean = sum(components.values())

        # CI via simulation
        sims = self._simulate_points(player_id, gw, n_sim=500, backtest_mode=self.backtest_mode)
        ci_90 = (float(np.percentile(sims, 5)), float(np.percentile(sims, 95)))

        confidence = mins_pred.confidence

        return PointEstimate(
            mean=mean,
            ci_90=ci_90,
            components=components,
            method_version="xpts-v1",
            confidence=confidence,
        )

    def predict_horizon(self, player_id: int, start_gw: int) -> PlayerXpts:
        """Predict xPts for a player over the horizon."""
        estimates = []
        total_mean = 0.0
        total_sims = []

        for gw in range(start_gw, min(start_gw + self.horizon, 39)):
            est = self.predict_player_gw(player_id, gw)
            estimates.append(est)
            total_mean += est.mean
            sims = self._simulate_points(player_id, gw, n_sim=500, backtest_mode=self.backtest_mode)
            total_sims.append(sims)

        if total_sims:
            combined = np.sum(total_sims, axis=0)
            total_ci = (float(np.percentile(combined, 5)), float(np.percentile(combined, 95)))
        else:
            total_ci = (0, 0)

        return PlayerXpts(
            player_id=player_id,
            gameweek=start_gw,
            estimates=estimates,
            total_mean=total_mean,
            total_ci_90=total_ci,
        )


class NaiveBaseline:
    """Naive baseline: ep_next or last GW points."""

    def __init__(self, db: Database, method: str = "ep_next"):
        self.db = db
        self.method = method

    def predict(self, player_id: int, gw: int) -> float:
        if self.method == "ep_next":
            player = self.db.get_player(player_id)
            if player:
                return float(player.get("ep_next", 0))
            return 0.0
        elif self.method == "last_gw":
            stats = self.db.get_player_gw(player_id, gw - 1)
            if stats:
                return float(stats.get("points", 0))
            return 0.0
        elif self.method == "season_avg":
            # Compute PPG from historical player_gw rows only (avoid leakage)
            rows = self.db.fetchall(
                'SELECT points FROM player_gw WHERE player_id = ? AND gameweek < ? AND minutes > 0',
                (player_id, gw)
            )
            if rows:
                return float(sum(r["points"] for r in rows) / len(rows))
            return 0.0
        return 0.0

    def predict_player_gw(self, player_id: int, gw: int) -> PointEstimate:
        """Return PointEstimate for compatibility with XptsEngine."""
        pred = self.predict(player_id, gw)
        return PointEstimate(
            mean=pred,
            ci_90=(pred * 0.5, pred * 1.5),
            components={"base": pred},
            method_version=f"naive-{self.method}",
            confidence="medium",
        )


class SeasonAvgXptsEngine:
    """
    Fallback xPts engine using season average points × minutes model × fixture factor.

    This is used when the component xPts model doesn't beat the naive baseline in backtest.
    """

    def __init__(
        self,
        db: Database,
        fixtures_model: FixturesModel,
        minutes_model: MinutesModel,
        backtest_mode: bool = False,
    ):
        self.db = db
        self.fixtures = fixtures_model
        self.minutes = minutes_model
        self.rules = get_rules_engine()
        self.backtest_mode = backtest_mode

    def predict_player_gw(self, player_id: int, gw: int) -> PointEstimate:
        """Predict xPts using season_avg × minutes × fixture_factor."""
        player = self.db.get_player(player_id)
        if not player:
            return PointEstimate(0, (0, 0), {}, "season_avg-fallback", "low")

        etype = player["element_type"]
        team_id = player["team_id"]

        # Get fixture
        fixtures = self.fixtures.db.get_fixtures_for_gameweek(gw)
        fixture = None
        is_home = True
        for f in fixtures:
            if f["home_team_id"] == team_id:
                fixture = f
                is_home = True
                opp_id = f["away_team_id"]
                break
            elif f["away_team_id"] == team_id:
                fixture = f
                is_home = False
                opp_id = f["home_team_id"]
                break

        if not fixture:
            return PointEstimate(0, (0, 0), {}, "season_avg-fallback", "low")

        # Get minutes prediction
        mins_pred = self.minutes.predict(player_id, gw, backtest_mode=self.backtest_mode)
        p_start = mins_pred.p_start
        exp_mins = mins_pred.expected_minutes

        # Get season average points (ppg)
        if self.backtest_mode:
            # Compute PPG from player_gw rows with gameweek < gw ONLY
            rows = self.db.fetchall('''
                SELECT points FROM player_gw
                WHERE player_id = ? AND gameweek < ? AND minutes > 0
            ''', (player_id, gw))
            points_list = [row["points"] for row in rows]
            ppg = sum(points_list) / len(points_list) if points_list else 0.0
        else:
            ppg = player.get("points_per_game", 2.0)

        # Get fixture-specific factors
        ratings = self.fixtures.compute_team_ratings(gw, 6)
        team = ratings.get(team_id)
        opp = ratings.get(opp_id)

        if is_home:
            lambda_for = self.fixtures.LEAGUE_AVG_GOALS * team.attack_home * opp.defence_away
            lambda_against = self.fixtures.LEAGUE_AVG_GOALS * opp.attack_away * team.defence_home
        else:
            lambda_for = self.fixtures.LEAGUE_AVG_GOALS * team.attack_away * opp.defence_home
            lambda_against = self.fixtures.LEAGUE_AVG_GOALS * opp.attack_home * team.defence_away

        cs_prob = float(np.exp(-lambda_against))

        # Position-specific fixture factor
        if etype in (1, 2):  # GK, DEF
            # Defender: factor increases with clean sheet probability
            # CS 0.10 -> 0.70, CS 0.50 -> 1.50
            opp_factor = 0.7 + (cs_prob - 0.10) * 2.0
            opp_factor = float(np.clip(opp_factor, 0.5, 2.0))
        else:  # MID, FWD
            # Attacker: factor increases with lambda_for
            # lambda 0.75 -> 0.70, lambda 2.25 -> 1.50
            rel_lambda = lambda_for / self.fixtures.LEAGUE_AVG_GOALS
            opp_factor = 0.7 + (rel_lambda - 0.75) * (0.8 / 1.5)
            opp_factor = float(np.clip(opp_factor, 0.5, 2.0))

        # Expected points = ppg * (exp_mins / 90) * p_start * opp_factor
        exp_points = ppg * (exp_mins / 90.0) * p_start * opp_factor

        components = {
            "season_avg_base": exp_points,
            "fixture_factor": opp_factor,
            "p_start": p_start,
            "expected_minutes": exp_mins,
            "lambda_for": lambda_for,
            "lambda_against": lambda_against,
            "cs_prob": cs_prob,
        }

        return PointEstimate(
            mean=exp_points,
            ci_90=(exp_points * 0.5, exp_points * 1.5),
            components=components,
            method_version="season_avg-fallback",
            confidence=mins_pred.confidence,
        )

    def predict_horizon(self, player_id: int, start_gw: int) -> PlayerXpts:
        """Predict xPts over horizon."""
        estimates = []
        total_mean = 0.0
        total_sims = []

        for gw in range(start_gw, min(start_gw + 5, 39)):
            est = self.predict_player_gw(player_id, gw)
            estimates.append(est)
            total_mean += est.mean
            # Simple simulation
            import numpy as np
            sims = np.random.normal(est.mean, est.mean * 0.3, 500)
            total_sims.append(sims)

        if total_sims:
            combined = np.sum(total_sims, axis=0)
            total_ci = (float(np.percentile(combined, 5)), float(np.percentile(combined, 95)))
        else:
            total_ci = (0, 0)

        return PlayerXpts(
            player_id=player_id,
            gameweek=start_gw,
            estimates=estimates,
            total_mean=total_mean,
            total_ci_90=total_ci,
        )

    def _opponent_factor(self, team_id: int, opponent_id: int, is_home: bool, current_gw: int) -> float:
        """Opponent adjustment factor based on position-specific fixture difficulty.

        For attackers: factor increases with lambda_for (expected goals scored)
        For defenders/GK: factor increases with cs_prob (clean sheet probability)
        """
        ratings = self.fixtures.compute_team_ratings(current_gw, 6)
        team = ratings.get(team_id)
        opp = ratings.get(opponent_id)
        if not team or not opp:
            return 1.0

        if is_home:
            # lambda_for = league_avg * team.attack_home * opp.defence_away
            lambda_for = self.fixtures.LEAGUE_AVG_GOALS * team.attack_home * opp.defence_away
            # lambda_against = league_avg * opp.attack_away * team.defence_home
            lambda_against = self.fixtures.LEAGUE_AVG_GOALS * opp.attack_away * team.defence_home
        else:
            lambda_for = self.fixtures.LEAGUE_AVG_GOALS * team.attack_away * opp.defence_home
            lambda_against = self.fixtures.LEAGUE_AVG_GOALS * opp.attack_home * team.defence_away

        cs_prob = float(np.exp(-lambda_against))

        # Use the raw ratings to compute position-specific factors
        # We'll determine position from the player when this is called
        # For now return a balanced factor that will be adjusted by position in predict_player_gw
        return float(np.clip(lambda_for / self.fixtures.LEAGUE_AVG_GOALS, 0.5, 2.0))


def get_xpts_engine(db: Database, fixtures_model, minutes_model, use_fallback: bool = False) -> XptsEngine:
    """Get xPts engine instance. If use_fallback, returns SeasonAvgXptsEngine."""
    if use_fallback:
        return SeasonAvgXptsEngine(db, fixtures_model, minutes_model)
    return XptsEngine(db, fixtures_model, minutes_model)