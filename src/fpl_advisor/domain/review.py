"""Review engine - generates GW review with score breakdown."""
from dataclasses import dataclass
from typing import Dict, List, Optional

from .autosub import apply_autosubs, AutosubResult
from .captain import determine_captain, CaptainResult, get_captain_multiplier
from .scoring import ScoringEngine, PlayerPointsBreakdown
from .rules import get_rules_engine


@dataclass
class ReviewPlayer:
    """Player in review output."""
    slot: int
    player_id: int
    name: str
    position: str
    team: str
    minutes: int
    started: bool
    raw_points: int
    multiplier: int
    counted_points: int
    breakdown: Dict
    is_captain: bool
    is_vice_captain: bool
    autosub: bool = False
    autosub_out: bool = False
    original_slot: Optional[int] = None


@dataclass
class ReviewResult:
    """Complete GW review result."""
    gameweek: int
    gw_status: str
    chip: Optional[str]
    official_points: int
    computed_points: int
    transfers_cost: int
    points_on_bench: int
    players: List[ReviewPlayer]
    autosub_result: AutosubResult
    captain_result: CaptainResult
    reconciliation_match: bool
    reconciliation_details: str


class ReviewEngine:
    """Generate GW review with full score breakdown."""

    def __init__(self, db, rules_engine=None, scoring_engine=None):
        self.db = db
        self.rules = rules_engine or get_rules_engine()
        self.scoring = scoring_engine or ScoringEngine(self.rules)

    def review_gameweek(self, gameweek: int) -> ReviewResult:
        """Generate full review for a gameweek."""
        # Get data
        picks = self.db.get_my_picks(gameweek)
        my_gw = self.db.get_my_gw(gameweek)

        if not my_gw:
            raise ValueError(f"No official data for GW {gameweek}")

        official_points = my_gw["points"]
        transfers_cost = my_gw.get("transfers_cost", 0)
        chip = my_gw.get("chip")
        points_on_bench = my_gw.get("points_on_bench", 0)

        # Enrich picks with player info (element_type, etc.)
        for p in picks:
            player_info = self.db.get_player(p["player_id"])
            if player_info:
                p["element_type"] = player_info["element_type"]

        # Separate starters and bench
        starters = [p for p in picks if p["slot"] <= 11]
        bench = [p for p in picks if p["slot"] > 11]

        # Get live minutes
        live_minutes = {}
        for p in picks:
            stats = self.db.get_player_gw(p["player_id"], gameweek)
            live_minutes[p["player_id"]] = stats["minutes"] if stats else 0

        # Apply autosubs
        autosub_result = apply_autosubs(starters, bench, live_minutes, self.rules)

        # Determine captain
        captain_result = determine_captain(
            autosub_result.final_xi, live_minutes, chip, self.rules
        )

        # Compute points for all 15 players
        review_players = []
        total_computed = 0

        # Process final XI (starters after autosubs)
        for player in autosub_result.final_xi:
            pid = player["player_id"]
            stats = self.db.get_player_gw(pid, gameweek)
            if not stats:
                continue

            # Get player info
            player_info = self.db.get_player(pid)

            # Compute breakdown
            breakdown = self.scoring.compute_player_points(stats, player["element_type"])

            # Get multiplier
            multiplier = get_captain_multiplier(pid, captain_result)

            raw_points = breakdown.total()
            counted_points = raw_points * multiplier

            total_computed += counted_points

            review_players.append(ReviewPlayer(
                slot=player["slot"],
                player_id=pid,
                name=f"{player_info['first_name']} {player_info['second_name']}",
                position=self._position_name(player["element_type"]),
                team=self._team_name(player_info["team_id"]),
                minutes=stats["minutes"],
                started=stats["minutes"] > 0,
                raw_points=raw_points,
                multiplier=multiplier,
                counted_points=counted_points,
                breakdown=breakdown.to_dict(),
                is_captain=player.get("is_captain", False),
                is_vice_captain=player.get("is_vice_captain", False),
                autosub=player.get("autosub_in", False),
                autosub_out=False,
                original_slot=player.get("original_slot"),
            ))

        # Process bench (not counted unless bench boost)
        is_bench_boost = chip == "bboost" or chip == "benchboost"
        for player in bench:
            pid = player["player_id"]
            stats = self.db.get_player_gw(pid, gameweek)
            if not stats:
                continue

            player_info = self.db.get_player(pid)
            breakdown = self.scoring.compute_player_points(stats, player["element_type"])
            raw_points = breakdown.total()
            multiplier = 1

            if is_bench_boost:
                multiplier = get_captain_multiplier(pid, captain_result)
                total_computed += raw_points * multiplier

            review_players.append(ReviewPlayer(
                slot=player["slot"],
                player_id=pid,
                name=f"{player_info['first_name']} {player_info['second_name']}",
                position=self._position_name(player["element_type"]),
                team=self._team_name(player_info["team_id"]),
                minutes=stats["minutes"],
                started=stats["minutes"] > 0,
                raw_points=raw_points,
                multiplier=multiplier,
                counted_points=raw_points * multiplier,
                breakdown=breakdown.to_dict(),
                is_captain=player.get("is_captain", False),
                is_vice_captain=player.get("is_vice_captain", False),
                autosub=False,
            ))

        # Mark autosubbed-out players
        for sub in autosub_result.triggered:
            out_pid = sub["out_player"]
            for rp in review_players:
                if rp.player_id == out_pid:
                    rp.autosub_out = True
                    break

        reconciliation_match = (total_computed - transfers_cost) == official_points
        reconciliation_details = f"computed {total_computed} - transfers {transfers_cost} = {total_computed - transfers_cost} vs official {official_points}"

        return ReviewResult(
            gameweek=gameweek,
            gw_status=my_gw.get("status", "finished"),
            chip=chip,
            official_points=official_points,
            computed_points=total_computed - transfers_cost,
            transfers_cost=transfers_cost,
            points_on_bench=points_on_bench,
            players=review_players,
            autosub_result=autosub_result,
            captain_result=captain_result,
            reconciliation_match=reconciliation_match,
            reconciliation_details=reconciliation_details,
        )

    def _position_name(self, element_type: int) -> str:
        return {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}.get(element_type, "UNK")

    def _team_name(self, team_id: int) -> str:
        team = self.db.fetchone("SELECT short_name FROM teams WHERE team_id = ?", (team_id,))
        return team["short_name"] if team else str(team_id)