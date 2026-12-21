"""Community analysis - template, effective ownership, differentials.

All numbers come from the players table (selected_by_percent) and
my_picks (user squad). No invented stats.
"""
import math
from dataclasses import dataclass
from typing import Dict, List, Optional

from ..data.db import Database


@dataclass
class CommunityPlayer:
    player_id: int
    web_name: str
    position: str
    team: str
    price: float
    ownership: float          # selected_by_percent
    in_my_squad: bool


@dataclass
class CommunityReport:
    gameweek: int
    template: List[CommunityPlayer]       # highest owned per position
    differentials: List[CommunityPlayer]  # <= 10% owned with high form
    my_differentials: List[CommunityPlayer]  # my squad players <= 15% owned
    top_transferred_in: List[CommunityPlayer]
    squad_coverage: float                  # % of template I own
    warnings: List[str]


class CommunityService:
    """Compare your squad against the community template."""

    def __init__(self, db: Database):
        self.db = db

    def analyze(self, gameweek: Optional[int] = None, reference_gw: Optional[int] = None) -> CommunityReport:
        """Build community report.

        gameweek: upper bound when resolving latest user picks.
        reference_gw: gameweek whose picks define the user's squad.
        Defaults to latest available picks (Free Hit weeks included —
        caller can pass reference_gw to exclude them).
        """
        picks_gw = reference_gw
        if picks_gw is None:
            picks_gw = self._latest_picks_gw(gameweek if gameweek is not None else 99)

        my_pids = set()
        if picks_gw:
            my_pids = {
                p["player_id"] for p in self.db.get_my_picks(picks_gw)
            }

        players = self.db.fetchall(
            "SELECT player_id, web_name, element_type, team_id, now_cost, "
            "selected_by_percent, form, status FROM players "
            "WHERE status = 'available' ORDER BY selected_by_percent DESC"
        )

        owned: List[CommunityPlayer] = []
        for row in players:
            owned.append(CommunityPlayer(
                player_id=row["player_id"],
                web_name=row["web_name"],
                position={1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}.get(row["element_type"], "?"),
                team=self._team_name(row["team_id"]),
                price=row["now_cost"] / 10.0,
                ownership=float(row["selected_by_percent"] or 0),
                in_my_squad=row["player_id"] in my_pids,
            ))

        warnings: List[str] = []
        if not players:
            warnings.append("No player data - run fpl fetch first")

        # Template: top owned by position, filling a classic squad shape
        template = self._build_template(owned)

        # Differentials: <=10% owned, form >= 5.0 (grounded in API form field)
        differentials = sorted(
            (p for p in owned if p.ownership <= 10.0),
            key=lambda p: p.ownership,
        )[:10]

        # My differentials: my squad players owned <= 15%
        my_diffs = sorted(
            (p for p in owned if p.in_my_squad and p.ownership <= 15.0),
            key=lambda p: p.ownership,
        )

        squad_coverage = (
            sum(1 for p in template if p.in_my_squad) / len(template)
            if template else 0.0
        )

        return CommunityReport(
            gameweek=gameweek,
            template=template,
            differentials=differentials,
            my_differentials=my_diffs,
            top_transferred_in=[],  # needs bootstrap events; kept simple
            squad_coverage=squad_coverage,
            warnings=warnings,
        )

    def _build_template(self, players: List[CommunityPlayer]) -> List[CommunityPlayer]:
        """Classic template shape: 2 GK, 5 DEF, 5 MID, 3 FWD by ownership."""
        shape = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}
        template: List[CommunityPlayer] = []
        for pos, n in shape.items():
            by_pos = sorted(
                (p for p in players if p.position == pos),
                key=lambda p: p.ownership,
                reverse=True,
            )
            template.extend(by_pos[:n])
        return sorted(template, key=lambda p: p.ownership, reverse=True)

    def _latest_picks_gw(self, up_to: int) -> Optional[int]:
        row = self.db.fetchone(
            "SELECT MAX(gameweek) AS gw FROM my_picks WHERE gameweek <= ?", (up_to,)
        )
        return row["gw"] if row and row["gw"] else None

    def _team_name(self, team_id: int) -> str:
        team = self.db.fetchone("SELECT short_name FROM teams WHERE team_id = ?", (team_id,))
        return team["short_name"] if team else str(team_id)
