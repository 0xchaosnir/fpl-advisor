"""Chips analysis - blank/double GWs, chip availability, recommendations."""
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from ..data.db import Database
from ..domain.fixtures import FixturesModel
from ..domain.minutes import MinutesModel
from ..domain.xpts import XptsEngine
from ..domain.rules import get_rules_engine


@dataclass
class BlankDoubleGW:
    """Blank or double gameweek info."""
    gameweek: int
    type: str  # "blank", "double", "normal"
    teams_blank: List[int]
    teams_double: List[int]
    affected_players: int


@dataclass
class ChipStatus:
    """Chip availability status."""
    name: str
    available: bool
    used_gw: Optional[int]
    half_season: int  # 1 or 2
    gws_remaining: int
    expires_gw: int


@dataclass
class FHRecommendation:
    """Free Hit target recommendation."""
    target_gw: int
    reason: str
    blank_teams: List[int]
    blank_players_count: int
    xpts_gain_vs_normal: float


@dataclass
class BBCandidate:
    """Bench Boost candidate evaluation."""
    gameweek: int
    bench_xpts: float
    bench_ci_90: Tuple[float, float]
    total_xpts: float
    total_ci_90: Tuple[float, float]
    net_gain_vs_normal: float
    reason: str


@dataclass
class TCCandidate:
    """Triple Captain candidate evaluation."""
    gameweek: int
    player_id: int
    player_name: str
    captain_xpts: float
    captain_ci_90: Tuple[float, float]
    triple_xpts: float
    triple_ci_90: Tuple[float, float]
    net_gain_vs_normal: float
    reason: str


@dataclass
class ChipsAdvice:
    """Complete chips advice."""
    gameweek: int
    blank_double_gws: List[BlankDoubleGW]
    chip_status: List[ChipStatus]
    fh_recommendation: Optional[FHRecommendation]
    bb_candidates: List[BBCandidate]
    tc_candidates: List[TCCandidate]
    warnings: List[str]


class ChipsService:
    """Analyze chips and blank/double gameweeks."""

    def __init__(
        self,
        db: Database,
        fixtures_model: FixturesModel,
        minutes_model: MinutesModel,
        xpts_engine: XptsEngine,
    ):
        self.db = db
        self.fixtures = fixtures_model
        self.minutes = minutes_model
        self.xpts = xpts_engine
        self.rules = get_rules_engine()

    def analyze(self, current_gw: int) -> ChipsAdvice:
        """Generate complete chips advice."""
        # 1. Detect blank/double GWs
        blank_double = self._detect_blank_double_gws(current_gw)

        # 2. Get chip status
        chip_status = self._get_chip_status(current_gw)

        # 3. Free Hit recommendation
        fh_rec = self._recommend_free_hit(current_gw, blank_double)

        # 4. Bench Boost candidates
        bb_candidates = self._evaluate_bench_boost(current_gw, blank_double)

        # 5. Triple Captain candidates
        tc_candidates = self._evaluate_triple_captain(current_gw, blank_double)

        # 6. Warnings
        warnings = self._generate_warnings(current_gw, chip_status, blank_double)

        return ChipsAdvice(
            gameweek=current_gw,
            blank_double_gws=blank_double,
            chip_status=chip_status,
            fh_recommendation=fh_rec,
            bb_candidates=bb_candidates,
            tc_candidates=tc_candidates,
            warnings=warnings,
        )

    def _detect_blank_double_gws(self, current_gw: int) -> List:
        """Detect blank and double gameweeks from fixtures."""
        from dataclasses import dataclass

        @dataclass
        class BDResult:
            gameweek: int
            type: str
            teams_blank: List[int]
            teams_double: List[int]
            affected_players: int

        results = []

        # Check GWs from current to end of season
        for gw in range(current_gw, 39):
            fixtures = self.fixtures.db.get_fixtures_for_gameweek(gw)
            if not fixtures:
                continue

            # Count fixtures per team
            team_fixture_count = {}
            for f in fixtures:
                if f.get("finished"):
                    continue
                home = f["home_team_id"]
                away = f["away_team_id"]
                team_fixture_count[home] = team_fixture_count.get(home, 0) + 1
                team_fixture_count[away] = team_fixture_count.get(away, 0) + 1

            # Find blanks (0 fixtures) and doubles (2 fixtures)
            blank_teams = [tid for tid, count in team_fixture_count.items() if count == 0]
            double_teams = [tid for tid, count in team_fixture_count.items() if count >= 2]

            # Count affected players (owned by user)
            affected = 0
            if blank_teams or double_teams:
                picks = self.db.get_my_picks(gw) or self.db.get_my_picks(current_gw)
                if picks:
                    for pick in picks:
                        player = self.db.get_player(pick["player_id"])
                        if player and player["team_id"] in blank_teams + double_teams:
                            affected += 1

            if blank_teams or double_teams:
                gw_type = "double" if double_teams else "blank"
                if blank_teams and double_teams:
                    gw_type = "blank_and_double"
                results.append(BDResult(gw, gw_type, blank_teams, double_teams, affected))

        return results

    def _get_chip_status(self, current_gw: int) -> List:
        """Get chip availability status for both half-seasons."""
        from dataclasses import dataclass

        @dataclass
        class CSResult:
            name: str
            available: bool
            used_gw: Optional[int]
            half_season: int
            gws_remaining: int
            expires_gw: int

        # Get chip history
        history = self.db.fetchall("SELECT gameweek, chip FROM my_gw WHERE chip IS NOT NULL")
        chips_used_by_half = {1: {}, 2: {}}
        for h in history:
            chip = h.get("chip")
            gw = h.get("gameweek")
            if chip and gw:
                half = 1 if gw <= 19 else 2
                chips_used_by_half[half][chip] = gw

        # Chip sets: Set 1 (GW1-19), Set 2 (GW20-38)
        # Note: DB stores chip names as 'wildcard', 'freehit', 'bboost', '3xc'
        chip_sets = [
            {"half": 1, "start": 1, "end": 19, "chips": ["wildcard", "freehit", "bboost", "3xc"]},
            {"half": 2, "start": 20, "end": 38, "chips": ["wildcard", "freehit", "bboost", "3xc"]},
        ]

        results = []
        for cs in chip_sets:
            half = cs["half"]
            start_gw = cs["start"]
            end_gw = cs["end"]

            # Determine which GWs are in this half-season
            current_half = 1 if current_gw <= 19 else 2

            # Only show chips for current and future half-seasons
            if half < current_half:
                continue

            for chip_name in cs["chips"]:
                used_gw = chips_used_by_half[half].get(chip_name)
                available = used_gw is None

                # Chip not used yet - check if it's in current half
                if available and half == current_half:
                    gws_remaining = max(0, end_gw - current_gw + 1)
                elif available and half > current_half:
                    gws_remaining = end_gw - start_gw + 1
                else:
                    gws_remaining = 0

                # Map chip names (DB uses 'bboost' not 'benchboost')
                display_name = {
                    "wildcard": "Wildcard",
                    "freehit": "Free Hit",
                    "bboost": "Bench Boost",
                    "3xc": "Triple Captain",
                }.get(chip_name, chip_name)

                expires_gw = end_gw
                results.append(CSResult(
                    name=display_name,
                    available=available,
                    used_gw=used_gw,
                    half_season=half,
                    gws_remaining=gws_remaining,
                    expires_gw=expires_gw,
                ))

        return results

    def _recommend_free_hit(self, current_gw: int, blank_double: List) -> Optional:
        """Recommend Free Hit target gameweek."""
        from dataclasses import dataclass

        @dataclass
        class FHResult:
            target_gw: int
            reason: str
            blank_teams: List[int]
            blank_players_count: int
            xpts_gain_vs_normal: float

        # Find blank GWs in current half-season
        current_half = 1 if current_gw <= 19 else 2
        end_gw = 19 if current_half == 1 else 38

        blank_gws = [bd for bd in blank_double if bd.type in ("blank", "blank_and_double") and current_gw <= bd.gameweek <= end_gw]

        if not blank_gws:
            return None

        # Find the blank GW with most user players affected
        best_bd = max(blank_gws, key=lambda b: b.affected_players)

        if best_bd.affected_players == 0:
            return None

        # Estimate xPts gain (simplified: FH allows you to field 11 players vs blank)
        xpts_gain = best_bd.affected_players * 2.0  # rough estimate

        return FHResult(
            target_gw=best_bd.gameweek,
            reason=f"Blank GW with {best_bd.affected_players} of your players affected",
            blank_teams=best_bd.teams_blank,
            blank_players_count=best_bd.affected_players,
            xpts_gain_vs_normal=xpts_gain,
        )

    def _evaluate_bench_boost(self, current_gw: int, blank_double: List) -> List:
        """Evaluate Bench Boost candidates."""
        from dataclasses import dataclass

        @dataclass
        class BBResult:
            gameweek: int
            bench_xpts: float
            bench_ci_90: Tuple[float, float]
            total_xpts: float
            total_ci_90: Tuple[float, float]
            net_gain_vs_normal: float
            reason: str

        candidates = []

        # Check GWs in current and next half-season
        current_half = 1 if current_gw <= 19 else 2
        end_gw = 19 if current_half == 1 else 38

        # Get user's current squad
        picks = self.db.get_my_picks(current_gw)
        if not picks:
            return []

        for gw in range(current_gw, min(current_gw + 5, end_gw + 1)):
            # Get bench players for this GW
            # (Assuming same squad structure for now)
            my_gw = self.db.get_my_picks(gw) or self.db.get_my_picks(current_gw)
            if not my_gw:
                continue

            bench = [p for p in my_gw if p["slot"] > 11]

            bench_total = 0
            bench_sims = []

            for b in bench:
                pred = self.minutes.predict(b["player_id"], gw, backtest_mode=False)
                est = self.xpts.predict_player_gw(b["player_id"], gw)
                bench_total += est.mean
                sims = self.xpts._simulate_points(b["player_id"], gw, n_sim=200)
                bench_sims.append(sims)

            if not bench_sims:
                continue

            combined = np.sum(bench_sims, axis=0)
            bench_ci = (float(np.percentile(combined, 5)), float(np.percentile(combined, 95)))

            # Net gain = bench xPts (since normally bench doesn't count)
            net_gain = bench_total

            candidates.append(BBResult(
                gameweek=gw,
                bench_xpts=bench_total,
                bench_ci_90=bench_ci,
                total_xpts=bench_total,
                total_ci_90=bench_ci,
                net_gain_vs_normal=net_gain,
                reason=f"Bench xPts: {bench_total:.1f} (CI: {bench_ci[0]:.1f}-{bench_ci[1]:.1f})",
            ))

        # Sort by net gain descending
        candidates.sort(key=lambda c: c.net_gain_vs_normal, reverse=True)
        return candidates[:3]

    def _evaluate_triple_captain(self, current_gw: int, blank_double: List) -> List:
        """Evaluate Triple Captain candidates."""
        from dataclasses import dataclass

        @dataclass
        class TCResult:
            gameweek: int
            player_id: int
            player_name: str
            captain_xpts: float
            captain_ci_90: Tuple[float, float]
            triple_xpts: float
            triple_ci_90: Tuple[float, float]
            net_gain_vs_normal: float
            reason: str

        candidates = []

        # Check GWs in current half-season
        current_half = 1 if current_gw <= 19 else 2
        end_gw = 19 if current_half == 1 else 38

        # Get current starters
        picks = self.db.get_my_picks(current_gw)
        if not picks:
            return []

        starters = [p for p in picks if p["slot"] <= 11]

        for gw in range(current_gw, min(current_gw + 5, end_gw + 1)):
            for starter in starters:
                pid = starter["player_id"]
                player = self.db.get_player(pid)
                if not player:
                    continue

                est = self.xpts.predict_player_gw(pid, gw)

                # Triple captain = 3x instead of 2x (assuming vc_inherits_chip_multiplier=False)
                normal_captain = est.mean * 2  # 2x
                triple_captain = est.mean * 3  # 3x
                net_gain = triple_captain - normal_captain

                candidates.append(TCResult(
                    gameweek=gw,
                    player_id=pid,
                    player_name=f"{player['first_name']} {player['second_name']}",
                    captain_xpts=normal_captain,
                    captain_ci_90=est.ci_90,
                    triple_xpts=triple_captain,
                    triple_ci_90=(est.ci_90[0] * 1.5, est.ci_90[1] * 1.5),
                    net_gain_vs_normal=net_gain,
                    reason=f"Triple captain gain: +{net_gain:.1f} xPts",
                ))

        # Sort by net gain descending
        candidates.sort(key=lambda c: c.net_gain_vs_normal, reverse=True)
        return candidates[:5]

    def _generate_warnings(self, current_gw: int, chip_status: List, blank_double: List) -> List[str]:
        """Generate chip-related warnings."""
        warnings = []

        # Expiring chips
        for cs in chip_status:
            if cs.available and cs.gws_remaining <= 3 and cs.half_season == (1 if current_gw <= 19 else 2):
                warnings.append(
                    f"{cs.name} expires GW{cs.expires_gw} ({cs.gws_remaining} GWs left)"
                )

        # Unused chips in current half-season
        current_half = 1 if current_gw <= 19 else 2
        for cs in chip_status:
            if cs.available and cs.half_season == current_half and cs.gws_remaining <= 1:
                warnings.append(
                    f"URGENT: {cs.name} expires this GW ({cs.expires_gw}) - use or lose!"
                )

        return warnings


import numpy as np