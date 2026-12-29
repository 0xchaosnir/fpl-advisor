"""Minutes model - predicts P(start) and expected minutes."""
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np

from .constants import NOT_AVAILABLE_STATUSES
from ..data.db import Database


@dataclass
class MinutesPrediction:
    """Prediction for a player's minutes."""
    player_id: int
    p_start: float  # probability of starting
    expected_minutes: float  # expected minutes given start
    expected_minutes_total: float  # p_start * expected_minutes
    confidence: str  # "high", "medium", "low"
    recent_starts: int
    total_gws: int


class MinutesModel:
    """
    Predict P(start) and expected minutes for a player.

    Uses:
    - Recent starts (last 4-6 GWs, heaviest on last 2-3)
    - chance_of_playing_next_round / status
    - News (injury, rotation risk)
    - Shrinks toward position average for small samples
    - Resets after long injury or role change
    """

    def __init__(self, db: Database):
        self.db = db
        self._position_avg_starts_by_gw = {}
        self._position_avg_mins_by_gw = {}

    def _compute_position_averages(self, current_gw: int, lookback: int = 6):
        """Compute position-level averages for shrinkage (cached per GW)."""
        if current_gw in self._position_avg_starts_by_gw:
            return

        starts_by_etype = {}
        mins_by_etype = {}

        for etype in [1, 2, 3, 4]:
            players = self.db.fetchall(
                """SELECT pg.player_id, pg.minutes, pg.started
                   FROM player_gw pg
                   JOIN players p ON pg.player_id = p.player_id
                   WHERE p.element_type = ? AND pg.gameweek < ? AND pg.gameweek >= ?""",
                (etype, current_gw, max(1, current_gw - lookback))
            )
            if not players:
                starts_by_etype[etype] = 0.7
                mins_by_etype[etype] = 60
                continue

            starts = [p["started"] for p in players if p["started"] is not None]
            mins = [p["minutes"] for p in players if p["minutes"] > 0]

            starts_by_etype[etype] = np.mean(starts) if starts else 0.7
            mins_by_etype[etype] = np.mean(mins) if mins else 60

        self._position_avg_starts_by_gw[current_gw] = starts_by_etype
        self._position_avg_mins_by_gw[current_gw] = mins_by_etype

    def predict(self, player_id: int, current_gw: int, lookback: int = 6, backtest_mode: bool = False) -> MinutesPrediction:
        """Predict minutes for a player in the next gameweek.

        Args:
            backtest_mode: If True, ignores status, chance_of_playing_next_round, news,
                          and points_per_game. Uses only player_gw rows with gameweek < current_gw.
                          Live predictions (backtest_mode=False) use all available current-state fields.
        """
        player = self.db.get_player(player_id)
        if not player:
            return MinutesPrediction(
                player_id=player_id, p_start=0.0, expected_minutes=0.0,
                expected_minutes_total=0.0, confidence="low",
                recent_starts=0, total_gws=0
            )

        # Compute position averages if not cached
        self._compute_position_averages(current_gw, lookback)

        # Get recent GW stats
        recent_gws = list(range(max(1, current_gw - lookback), current_gw))
        recent_stats = []
        for gw in recent_gws:
            stats = self.db.get_player_gw(player_id, gw)
            if stats:
                recent_stats.append(stats)

        if not recent_stats:
            # No history - use position average with low confidence
            pos = player["element_type"]
            pos_starts = self._position_avg_starts_by_gw.get(current_gw, {}).get(pos, 0.5)
            pos_mins = self._position_avg_mins_by_gw.get(current_gw, {}).get(pos, 60)
            if not backtest_mode:
                pos_starts = self._apply_availability(player, pos_starts, pos_starts)
            return MinutesPrediction(
                player_id=player_id, p_start=pos_starts, expected_minutes=pos_mins,
                expected_minutes_total=pos_starts * pos_mins, confidence="low",
                recent_starts=0, total_gws=0
            )

        # Calculate P(start) from recent starts (weighted toward recent)
        weights = np.exp(np.linspace(-np.log(2) * len(recent_stats) / 3, 0, len(recent_stats)))
        weights = weights / weights.sum()

        start_values = [1.0 if s.get("started", False) else 0.0 for s in recent_stats]
        p_start = np.average(start_values, weights=weights)

        # Availability is applied once, at the end (live mode only)
        chance = None if backtest_mode else player.get("chance_of_playing_next_round")

        # Expected minutes given start
        started_stats = [s for s in recent_stats if s.get("started", False)]
        if started_stats:
            exp_mins = np.mean([s["minutes"] for s in started_stats])
        else:
            pos = player["element_type"]
            exp_mins = self._position_avg_mins_by_gw.get(current_gw, {}).get(pos, 60)

        # Shrink toward position average for small samples
        total_gws = len(recent_stats)
        if total_gws < lookback:
            pos = player["element_type"]
            shrink = (lookback - total_gws) / lookback * 0.5
            p_start = p_start * (1 - shrink) + self._position_avg_starts_by_gw.get(current_gw, {}).get(pos, 0.7) * shrink
            exp_mins = exp_mins * (1 - shrink) + self._position_avg_mins_by_gw.get(current_gw, {}).get(pos, 60) * shrink

        # Check for long injury reset (live mode only)
        if not backtest_mode:
            before_reset = p_start
            p_start, exp_mins = self._check_injury_reset(player, p_start, exp_mins, recent_stats)
            p_start = self._apply_availability(player, p_start, before_reset)

        expected_total = p_start * exp_mins

        # Confidence
        if total_gws >= lookback and chance is not None:
            confidence = "high"
        elif total_gws >= lookback // 2:
            confidence = "medium"
        else:
            confidence = "low"

        recent_start_count = sum(1 for s in recent_stats if s.get("started", False))

        return MinutesPrediction(
            player_id=player_id,
            p_start=float(np.clip(p_start, 0, 1)),
            expected_minutes=float(exp_mins),
            expected_minutes_total=float(expected_total),
            confidence=confidence,
            recent_starts=recent_start_count,
            total_gws=total_gws,
        )

    @staticmethod
    def _apply_availability(player: Dict, p_start: float, unadjusted: float) -> float:
        """Apply status and chance of playing to p_start (live mode only).

        `unadjusted` is p_start before the news rules, so that a doubtful
        player with no percentage is not penalised twice.
        """
        status = player.get("status")
        chance = player.get("chance_of_playing_next_round")
        # "doubtful" follows the percentage, so it is not zeroed here
        if status in NOT_AVAILABLE_STATUSES - {"doubtful"}:
            return 0.0
        if chance is not None:
            return p_start * chance / 100.0
        if status == "doubtful":
            return min(p_start, unadjusted * 0.5)
        return p_start

    def _check_injury_reset(self, player: Dict, p_start: float, exp_mins: float, recent_stats: List) -> tuple:
        """Check for long injury or role change and reset predictions."""
        # Check if player missed many recent GWs (long injury)
        if len(recent_stats) >= 3:
            recent_mins = [s.get("minutes", 0) for s in recent_stats[-3:]]
            if all(m == 0 for m in recent_mins):
                # Check if they played before
                all_mins = [s.get("minutes", 0) for s in recent_stats]
                if any(m > 0 for m in all_mins[:-3]):
                    # Was playing, now injured - reset to low
                    return 0.1, 0.0

        chance = player.get("chance_of_playing_next_round")
        news = player.get("news", "")

        # If chance is provided, trust it - no hard reset override
        if chance is not None:
            return p_start, exp_mins

        # No numeric chance AND severe news - hard reset
        if any(kw in news.lower() for kw in ["ruled out", "out for", "long-term"]):
            return 0.1, 0.0

        # No numeric chance, soft news - moderate reduction
        if any(kw in news.lower() for kw in ["injury", "doubtful"]):
            p_start = p_start * 0.5
            return p_start, exp_mins

        return p_start, exp_mins

    def batch_predict(self, player_ids: List[int], current_gw: int) -> Dict[int, MinutesPrediction]:
        """Predict for multiple players."""
        return {pid: self.predict(pid, current_gw) for pid in player_ids}


def get_minutes_model(db: Database) -> MinutesModel:
    """Get minutes model instance."""
    return MinutesModel(db)