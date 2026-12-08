"""Scoring engine - computes player points from live stats."""
from dataclasses import dataclass
from typing import Dict, Optional

from .rules import get_rules_engine


@dataclass
class PlayerPointsBreakdown:
    """Detailed breakdown of a player's points."""
    player_id: int
    minutes: int
    goals: int
    assists: int
    clean_sheets: int
    goals_conceded: int
    saves: int
    bonus: int
    bps: int
    yellow_cards: int
    red_cards: int
    own_goals: int
    penalties_saved: int
    penalties_missed: int
    defensive_contribution: int

    # Computed points
    appearance_points: int = 0
    goal_points: int = 0
    assist_points: int = 0
    clean_sheet_points: int = 0
    goals_conceded_points: int = 0
    saves_points: int = 0
    penalty_save_points: int = 0
    penalty_miss_points: int = 0
    bonus_points: int = 0
    yellow_card_points: int = 0
    red_card_points: int = 0
    own_goal_points: int = 0
    defensive_contribution_points: int = 0

    def total(self) -> int:
        return (
            self.appearance_points + self.goal_points + self.assist_points +
            self.clean_sheet_points + self.goals_conceded_points +
            self.saves_points + self.penalty_save_points +
            self.penalty_miss_points + self.bonus_points +
            self.yellow_card_points + self.red_card_points +
            self.own_goal_points + self.defensive_contribution_points
        )

    def to_dict(self) -> Dict:
        return {
            "appearance": self.appearance_points,
            "goals": self.goal_points,
            "assists": self.assist_points,
            "clean_sheets": self.clean_sheet_points,
            "goals_conceded": self.goals_conceded_points,
            "saves": self.saves_points,
            "penalty_save": self.penalty_save_points,
            "penalty_miss": self.penalty_miss_points,
            "bonus": self.bonus_points,
            "yellow_card": self.yellow_card_points,
            "red_card": self.red_card_points,
            "own_goal": self.own_goal_points,
            "defensive_contribution": self.defensive_contribution_points,
            "total": self.total(),
        }


class ScoringEngine:
    """Compute player points from live stats using FPL rules."""

    def __init__(self, rules_engine=None):
        self.rules = rules_engine or get_rules_engine()

    def compute_player_points(self, stats: Dict, element_type: int) -> PlayerPointsBreakdown:
        """Compute points for a single player from their stats dict."""
        bp = PlayerPointsBreakdown(
            player_id=stats.get("player_id", 0),
            minutes=stats.get("minutes", 0),
            goals=stats.get("goals", 0),
            assists=stats.get("assists", 0),
            clean_sheets=stats.get("clean_sheets", 0),
            goals_conceded=stats.get("goals_conceded", 0),
            saves=stats.get("saves", 0),
            bonus=stats.get("bonus", 0),
            bps=stats.get("bps", 0),
            yellow_cards=stats.get("yellow_cards", 0),
            red_cards=stats.get("red_cards", 0),
            own_goals=stats.get("own_goals", 0),
            penalties_saved=stats.get("penalties_saved", 0),
            penalties_missed=stats.get("penalties_missed", 0),
            defensive_contribution=stats.get("defensive_contribution", 0),
        )

        scoring = self.rules.scoring

        # Appearance points
        if bp.minutes > 0:
            if bp.minutes >= 60:
                bp.appearance_points = scoring.appearance_60_plus
            else:
                bp.appearance_points = scoring.appearance_under_60

        # Goals
        bp.goal_points = bp.goals * self.rules.goal_points(element_type)

        # Assists
        bp.assist_points = bp.assists * scoring.assist

        # Clean sheets
        bp.clean_sheet_points = bp.clean_sheets * self.rules.clean_sheet_points(element_type)

        # Goals conceded (per 2 for GK/DEF)
        bp.goals_conceded_points = self.rules.goals_conceded_penalty(element_type, bp.goals_conceded)

        # Saves (per 3)
        bp.saves_points = self.rules.saves_points(bp.saves)

        # Penalty save
        bp.penalty_save_points = bp.penalties_saved * scoring.penalty_save

        # Penalty miss
        bp.penalty_miss_points = bp.penalties_missed * scoring.penalty_miss

        # Bonus (already computed by FPL)
        bp.bonus_points = bp.bonus

        # Cards
        bp.yellow_card_points = bp.yellow_cards * scoring.yellow_card
        bp.red_card_points = bp.red_cards * scoring.red_card

        # Own goal
        bp.own_goal_points = bp.own_goals * scoring.own_goal

        # Defensive contribution (DEFCON)
        if element_type == 2:  # DEF
            if bp.defensive_contribution >= self.rules.defcon.cbit_threshold_def:
                bp.defensive_contribution_points = scoring.defcon_points
        elif element_type in (3, 4):  # MID, FWD
            if bp.defensive_contribution >= self.rules.defcon.cbirt_threshold_mid_fwd:
                bp.defensive_contribution_points = scoring.defcon_points

        return bp

    def compute_from_live_element(self, element: Dict) -> PlayerPointsBreakdown:
        """Compute points from live element data."""
        stats = element.get("stats", {})
        element_type = element.get("element_type", 0)
        stats["player_id"] = element.get("id", 0)
        return self.compute_player_points(stats, element_type)


def compute_player_points(stats: Dict, element_type: int) -> PlayerPointsBreakdown:
    """Convenience function for computing points."""
    engine = ScoringEngine()
    return engine.compute_player_points(stats, element_type)