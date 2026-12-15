"""OddsAdjustedEngine — raw PPG adjusted by bookmaker-implied fixture difficulty.

Formula:
    prediction = raw_PPG × (λ_team / league_avg) ^ beta

Where:
    raw_PPG    = players.points_per_game (season aggregate)
    λ_team     = bookmaker-implied expected goals for the player's team
                 (from fixture_odds, via odds_model.derive_lambdas)
    league_avg = market-implied mean λ per team (default 1.465)
    beta       = damping exponent (default 0.5, calibrated in Step 6)

Falls back to raw_PPG (factor=1.0) when:
    - No fixture found for player's team in this GW
    - No fixture_odds row for the fixture
    - Odds missing required 1X2 columns
    - Player PPG is 0 or missing (bench player)

Design note: NO minutes scaling. Diagnostic showed it hurts (1.984 vs 1.903).
"""

from typing import Optional

from .xpts import PointEstimate
from .odds_model import derive_lambdas

LEAGUE_AVG_GOALS = 1.465   # market-implied mean λ per team (see handoff note)
DEFAULT_BETA = 0.5


class OddsAdjustedEngine:
    """Predicts player points as raw PPG × fixture factor from bookmaker odds."""

    def __init__(self, db, beta: float = DEFAULT_BETA,
                 league_avg: float = LEAGUE_AVG_GOALS):
        self.db = db
        self.beta = beta
        self.league_avg = league_avg
        self.method_version = f"odds_adjusted-beta{beta}"
        self.confidence = "medium"

    def predict_player_gw(self, player_id: int, gw: int) -> PointEstimate:
        player = self.db.get_player(player_id)
        if player is None:
            return self._make_estimate(0.0, {"base_ppg": 0.0, "factor": 1.0,
                                            "fallback_reason": "unknown_player"},
                                       "low", suffix="-unknown")

        ppg = float(player.get("points_per_game") or 0.0)
        team_id = player.get("team_id")

        if ppg <= 0.0 or team_id is None:
            return self._make_estimate(0.0, {"base_ppg": 0.0, "factor": 1.0,
                                            "fallback_reason": "no_ppg_or_team"},
                                       "low", suffix="-bench")

        fixture = self._get_fixture(gw, team_id)
        if fixture is None:
            return self._fallback(ppg, "no_fixture")

        odds = self._get_odds(fixture["fixture_id"])
        if odds is None:
            return self._fallback(ppg, "no_odds")

        if fixture["home_team_id"] == team_id:
            is_home = True
        elif fixture["away_team_id"] == team_id:
            is_home = False
        else:
            return self._fallback(ppg, "team_not_in_fixture")

        lh, la = derive_lambdas(
            odds["home_win_odds"], odds["draw_odds"], odds["away_win_odds"],
            odds["over_2_5_odds"], odds["under_2_5_odds"],
        )
        lam_team = lh if is_home else la
        factor = (lam_team / self.league_avg) ** self.beta

        return self._make_estimate(
            ppg * factor,
            {
                "base_ppg": ppg,
                "lam_team": lam_team,
                "beta": self.beta,
                "factor": factor,
            },
            "medium",
            suffix="",
        )

    def _get_fixture(self, gw: int, team_id: int) -> Optional[dict]:
        rows = self.db.fetchall(
            "SELECT fixture_id, gameweek, home_team_id, away_team_id "
            "FROM fixtures "
            "WHERE gameweek = ? AND (home_team_id = ? OR away_team_id = ?)",
            (gw, team_id, team_id),
        )
        return dict(rows[0]) if rows else None

    def _get_odds(self, fixture_id: int) -> Optional[dict]:
        rows = self.db.fetchall(
            "SELECT home_win_odds, draw_odds, away_win_odds, "
            "       over_2_5_odds, under_2_5_odds "
            "FROM fixture_odds "
            "WHERE fixture_id = ? "
            "ORDER BY fetched_at DESC LIMIT 1",
            (fixture_id,),
        )
        if not rows:
            return None
        d = dict(rows[0])
        if not all(d.get(k) for k in
                   ("home_win_odds", "draw_odds", "away_win_odds")):
            return None
        return d

    def _fallback(self, ppg: float, reason: str) -> PointEstimate:
        return self._make_estimate(
            ppg,
            {"base_ppg": ppg, "factor": 1.0, "fallback_reason": reason},
            "low",
            suffix="-fallback",
        )

    def _make_estimate(self, mean, components, confidence, suffix=""):
        return PointEstimate(
            mean=mean,
            ci_90=(mean * 0.6, mean * 1.4),
            components=components,
            method_version=self.method_version + suffix,
            confidence=confidence,
        )
