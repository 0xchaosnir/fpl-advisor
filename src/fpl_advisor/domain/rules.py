"""Rules engine - loads and provides access to FPL rules from YAML."""
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from ..config import get_rules, get_settings
from ..logging import get_logger

logger = get_logger(__name__)


@dataclass
class ScoringRules:
    """Scoring rules for a specific season."""
    appearance_under_60: int
    appearance_60_plus: int
    goal_gk: int
    goal_def: int
    goal_mid: int
    goal_fwd: int
    assist: int
    clean_sheet_gk: int
    clean_sheet_def: int
    clean_sheet_mid: int
    goals_conceded_gk_def: int  # per 2 goals
    saves_per_3: int
    penalty_save: int
    penalty_miss: int
    bonus_1st: int
    bonus_2nd: int
    bonus_3rd: int
    yellow_card: int
    red_card: int
    own_goal: int
    defcon_points: int


@dataclass
class DefconRules:
    """DEFCON threshold rules."""
    cbit_threshold_def: int
    cbirt_threshold_mid_fwd: int


@dataclass
class FreeTransferRules:
    """Free transfer rules."""
    accrual_per_gw: int
    max_accumulated: int
    hit_cost_points: int


@dataclass
class SquadRules:
    """Squad constraint rules."""
    size: int
    max_per_club: int
    formation_min: Dict[str, int]
    formation_max: Dict[str, int]


@dataclass
class ChipRules:
    """Chip configuration."""
    chip_sets: list


@dataclass
class CaptainRules:
    """Captain rules."""
    vc_inherits_chip_multiplier: bool


class RulesEngine:
    """Engine for accessing FPL rules."""

    def __init__(self):
        self._rules = get_rules()
        self._settings = get_settings()

    @property
    def season(self) -> str:
        return self._rules.season

    @property
    def scoring(self) -> ScoringRules:
        p = self._rules.points
        return ScoringRules(
            appearance_under_60=p["appearance_under_60"],
            appearance_60_plus=p["appearance_60_plus"],
            goal_gk=p["goal_gk"],
            goal_def=p["goal_def"],
            goal_mid=p["goal_mid"],
            goal_fwd=p["goal_fwd"],
            assist=p["assist"],
            clean_sheet_gk=p["clean_sheet_gk"],
            clean_sheet_def=p["clean_sheet_def"],
            clean_sheet_mid=p["clean_sheet_mid"],
            goals_conceded_gk_def=p["goals_conceded_gk_def"],
            saves_per_3=p["saves_per_3"],
            penalty_save=p["penalty_save"],
            penalty_miss=p["penalty_miss"],
            bonus_1st=p["bonus_1st"],
            bonus_2nd=p["bonus_2nd"],
            bonus_3rd=p["bonus_3rd"],
            yellow_card=p["yellow_card"],
            red_card=p["red_card"],
            own_goal=p["own_goal"],
            defcon_points=p["defcon_points"],
        )

    @property
    def defcon(self) -> DefconRules:
        d = self._rules.defcon
        return DefconRules(
            cbit_threshold_def=d["cbit_threshold_def"],
            cbirt_threshold_mid_fwd=d["cbirt_threshold_mid_fwd"],
        )

    @property
    def free_transfers(self) -> FreeTransferRules:
        ft = self._rules.free_transfers
        return FreeTransferRules(
            accrual_per_gw=ft["accrual_per_gw"],
            max_accumulated=ft["max_accumulated"],
            hit_cost_points=ft["hit_cost_points"],
        )

    @property
    def squad(self) -> SquadRules:
        s = self._rules.squad
        return SquadRules(
            size=s["size"],
            max_per_club=s["max_per_club"],
            formation_min=s["formation_min"],
            formation_max=s["formation_max"],
        )

    @property
    def chips(self) -> ChipRules:
        return ChipRules(chip_sets=self._rules.chips["chip_sets"])

    @property
    def captain(self) -> CaptainRules:
        c = self._rules.captain
        return CaptainRules(vc_inherits_chip_multiplier=c["vc_inherits_chip_multiplier"])

    @property
    def bench_boost_all_players_count(self) -> bool:
        return self._rules.bench_boost["all_players_count"]

    @property
    def provisional_warn(self) -> bool:
        return self._rules.provisional["warn_on_provisional"]

    @property
    def hit_cost(self) -> int:
        return self._settings.transfers.hit_cost_points

    def get_unverified_warnings(self) -> list[str]:
        """Get list of unverified rule warnings."""
        from ..config import get_unverified_rules
        return [f"rules.yaml:{path} is unverified" for path in get_unverified_rules()]

    def goal_points(self, element_type: int) -> int:
        """Get goal points for a position (1=GK, 2=DEF, 3=MID, 4=FWD)."""
        scoring = self.scoring
        if element_type == 1:
            return scoring.goal_gk
        elif element_type == 2:
            return scoring.goal_def
        elif element_type == 3:
            return scoring.goal_mid
        elif element_type == 4:
            return scoring.goal_fwd
        return 0

    def clean_sheet_points(self, element_type: int) -> int:
        """Get clean sheet points for a position."""
        scoring = self.scoring
        if element_type == 1:
            return scoring.clean_sheet_gk
        elif element_type == 2:
            return scoring.clean_sheet_def
        elif element_type == 3:
            return scoring.clean_sheet_mid
        return 0

    def goals_conceded_penalty(self, element_type: int, goals_conceded: int) -> int:
        """Calculate goals conceded penalty (per 2 goals for GK/DEF)."""
        if element_type in (1, 2):  # GK, DEF
            scoring = self.scoring
            return (goals_conceded // 2) * scoring.goals_conceded_gk_def
        return 0

    def saves_points(self, saves: int) -> int:
        """Calculate save points (per 3 saves)."""
        return (saves // 3) * self.scoring.saves_per_3


# Global rules engine instance
_rules_engine: Optional[RulesEngine] = None


def get_rules_engine() -> RulesEngine:
    """Get global rules engine instance."""
    global _rules_engine
    if _rules_engine is None:
        _rules_engine = RulesEngine()
    return _rules_engine


def set_rules_engine(engine: RulesEngine) -> None:
    """Set global rules engine (for testing)."""
    global _rules_engine
    _rules_engine = engine