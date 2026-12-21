"""Shared squad loading - single source of truth for base squad."""
from dataclasses import dataclass
from typing import List, Optional, Tuple

from ..data.db import Database


@dataclass
class SquadPlayer:
    """Player in squad with all needed info."""
    slot: int
    player_id: int
    multiplier: int
    is_captain: bool
    is_vice_captain: bool
    web_name: str
    first_name: str
    second_name: str
    team_id: int
    team_short: str
    element_type: int  # 1=GK, 2=DEF, 3=MID, 4=FWD
    position: str
    price: float
    xpts_next: float
    p_start: float
    status: str
    chance_next: Optional[int]


@dataclass
class BaseSquad:
    """Complete base squad for a planning gameweek."""
    planning_gw: int
    source_gw: int
    source_label: str
    players: List[SquadPlayer]
    bank: float
    squad_value: float
    total_value: float
    chip: Optional[str]


class SquadLoader:
    """Load base squad for planning gameweek, skipping Free Hit GWs."""

    def __init__(self, db: Database):
        self.db = db

    def get_base_squad(self, planning_gw: int) -> BaseSquad:
        """Load base squad for planning gameweek.

        Uses picks for planning_gw if they exist.
        Otherwise uses latest GW with picks whose chip is NOT 'freehit'.
        Prints source info. Errors if no valid source.
        """
        # Try exact planning GW first
        picks = self.db.get_my_picks(planning_gw)
        if picks:
            source_gw = planning_gw
            source_label = f"GW{planning_gw}"
        else:
            # Fall back to latest non-FH GW
            source_gw, source_label = self._find_latest_non_fh_gw(planning_gw)
            picks = self.db.get_my_picks(source_gw)

        if not picks:
            raise ValueError(f"No valid squad found for GW{planning_gw} or any prior non-FH GW")

        # Get bank and value from my_gw (latest <= planning_gw)
        my_gw_row = self.db.get_my_gw(source_gw)
        if my_gw_row is None:
            raise ValueError(f"No my_gw data for source GW{source_gw}")

        bank_tenths = int(my_gw_row["bank"])
        value_tenths = int(my_gw_row["value"])
        bank = bank_tenths / 10.0
        total_value = value_tenths / 10.0
        squad_value = total_value - bank

        # Get chip info
        chip = my_gw_row.get("chip")

        # Build player objects
        players = []
        for p in picks:
            player = self.db.get_player(p["player_id"])
            if not player:
                continue

            # Get xPts and p_start from xpts_engine/minutes_model (passed later)
            # For now, store basic info
            players.append(SquadPlayer(
                slot=p["slot"],
                player_id=p["player_id"],
                multiplier=p["multiplier"],
                is_captain=p["is_captain"],
                is_vice_captain=p["is_vice_captain"],
                web_name=player["web_name"],
                first_name=player["first_name"],
                second_name=player["second_name"],
                team_id=player["team_id"],
                team_short="",
                element_type=player["element_type"],
                position={1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}[player["element_type"]],
                price=player["now_cost"] / 10.0,
                xpts_next=0.0,  # filled by caller
                p_start=0.0,
                status=player.get("status", "available"),
                chance_next=player.get("chance_of_playing_next_round"),
            ))

        # Fill team short names
        team_ids = set(p.team_id for p in players)
        team_map = {}
        for tid in team_ids:
            team = self.db.get_team(tid)
            if team:
                team_map[tid] = team["short_name"]
        for p in players:
            p.team_short = team_map.get(p.team_id, str(p.team_id))

        return BaseSquad(
            planning_gw=planning_gw,
            source_gw=source_gw,
            source_label=source_label,
            players=players,
            bank=bank,
            squad_value=squad_value,
            total_value=total_value,
            chip=chip,
        )

    def _find_latest_non_fh_gw(self, up_to_gw: int) -> Tuple[int, str]:
        """Find latest GW <= up_to_gw with picks and chip != 'freehit'.

        Returns (source_gw, source_label) where source_label mentions
        any skipped Free Hit GWs, e.g. "GW14 (GW15 skipped: Free Hit)".
        """
        skipped_fhs = []
        for gw in range(up_to_gw - 1, 0, -1):
            my_gw = self.db.get_my_gw(gw)
            if my_gw and my_gw.get("chip") == "freehit":
                skipped_fhs.append(gw)
                continue
            picks = self.db.get_my_picks(gw)
            if picks:
                label = f"GW{gw}"
                if skipped_fhs:
                    skipped_str = ", ".join(f"GW{g}" for g in sorted(skipped_fhs))
                    label += f" ({skipped_str} skipped: Free Hit)"
                return gw, label
        raise ValueError(f"No non-FH squad found up to GW{up_to_gw - 1}")


def apply_transfers(
    squad: BaseSquad,
    transfers: List[Tuple[str, str]],  # (out_name, in_name)
    db: Database,
) -> Tuple[BaseSquad, List[str]]:
    """Apply transfers to squad in memory only.

    Args:
        squad: Base squad to modify
        transfers: List of (out_player_web_name, in_player_web_name) tuples
        db: Database for looking up in_player

    Returns:
        (modified_squad, list_of_applied_transfer_strings)
    """
    if not transfers:
        return squad, []

    # Build lookup by web_name for current squad players
    current_players = {p.web_name.lower(): p for p in squad.players}

    # Get team short names for in_players
    team_ids = set()
    for _, in_name in transfers:
        in_key = in_name.lower().strip()
        in_players = db.fetchall(
            "SELECT * FROM players WHERE LOWER(web_name) = ?", (in_key,)
        )
        if not in_players:
            in_players = db.fetchall(
                "SELECT * FROM players WHERE LOWER(web_name) LIKE ?", (f"%{in_key}%",)
            )
        if not in_players and len(in_key) > 3:
            in_players = db.fetchall(
                "SELECT * FROM players WHERE LOWER(web_name) LIKE ?", (f"%{in_key[1:]}%",)
            )
        if not in_players and " " in in_key:
            last_name = in_key.split()[-1]
            in_players = db.fetchall(
                "SELECT * FROM players WHERE LOWER(web_name) LIKE ?", (f"%{last_name}%",)
            )
        if in_players:
            team_ids.add(in_players[0]["team_id"])

    team_map = {}
    for tid in team_ids:
        team = db.fetchone("SELECT short_name FROM teams WHERE team_id = ?", (tid,))
        if team:
            team_map[tid] = team["short_name"]

    applied = []
    for out_name, in_name in transfers:
        out_key = out_name.lower().strip()
        in_key = in_name.lower().strip()

        if out_key not in current_players:
            raise ValueError(f"Player '{out_name}' not found in squad")

        out_player = current_players[out_key]

        # Look up in_player from database - try multiple search strategies
        # 1. Exact match (case-insensitive)
        in_players = db.fetchall(
            "SELECT * FROM players WHERE LOWER(web_name) = ?", (in_key,)
        )
        if not in_players:
            # 2. LIKE match with full key
            in_players = db.fetchall(
                "SELECT * FROM players WHERE LOWER(web_name) LIKE ?", (f"%{in_key}%",)
            )
        if not in_players:
            # 3. Try without first char (handles Ødegaard -> degaard)
            if len(in_key) > 3:
                in_players = db.fetchall(
                    "SELECT * FROM players WHERE LOWER(web_name) LIKE ?", (f"%{in_key[1:]}%",)
                )
        if not in_players and " " in in_key:
            # 4. Try with just last name
            last_name = in_key.split()[-1]
            in_players = db.fetchall(
                "SELECT * FROM players WHERE LOWER(web_name) LIKE ?", (f"%{last_name}%",)
            )
        if not in_players:
            raise ValueError(f"Player '{in_name}' not found in database")
        in_player = in_players[0]

        # Replace in squad
        out_player.web_name = in_player["web_name"]
        out_player.first_name = in_player["first_name"]
        out_player.second_name = in_player["second_name"]
        out_player.team_id = in_player["team_id"]
        out_player.team_short = team_map.get(in_player["team_id"], str(in_player["team_id"]))
        out_player.element_type = in_player["element_type"]
        out_player.position = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}[in_player["element_type"]]
        out_player.price = in_player["now_cost"] / 10.0
        out_player.xpts_next = 0.0  # will be re-enriched
        out_player.p_start = 0.0
        out_player.status = in_player.get("status", "available")
        out_player.chance_next = in_player.get("chance_of_playing_next_round")

        applied.append(f"{out_name}:{in_name}")

    return squad, applied


def enrich_squad_players(
    squad: BaseSquad,
    xpts_engine,
    minutes_model,
    fixtures_model,
    backtest_mode: bool = False,
) -> BaseSquad:
    """Enrich squad players with xPts, p_start, fixture, and status flags.

    Must be called after SquadLoader.get_base_squad() and apply_transfers().
    """
    for p in squad.players:
        # xPts and p_start
        xpts_est = xpts_engine.predict_player_gw(p.player_id, squad.planning_gw)
        p.xpts_next = xpts_est.mean
        pred = minutes_model.predict(p.player_id, squad.planning_gw, backtest_mode=backtest_mode)
        p.p_start = pred.p_start

        # Fixture opponent (from DB directly)
        fixture = fixtures_model.db.fetchone(
            "SELECT f.home_team_id, f.away_team_id, "
            "ht.short_name AS home_short, at.short_name AS away_short "
            "FROM fixtures f JOIN teams ht ON f.home_team_id = ht.team_id "
            "JOIN teams at ON f.away_team_id = at.team_id "
            "WHERE f.gameweek = ? AND (f.home_team_id = ? OR f.away_team_id = ?)",
            (squad.planning_gw, p.team_id, p.team_id),
        )
        if fixture:
            if fixture["home_team_id"] == p.team_id:
                p.opp = f"(H) {fixture['away_short']}"
            else:
                p.opp = f"(A) {fixture['home_short']}"
        else:
            p.opp = "?"

        # Status flag
        if p.status != "available":
            p.status_flag = p.status
        elif p.chance_next is not None and p.chance_next < 75:
            p.status_flag = f"chance={p.chance_next}%"
        else:
            p.status_flag = ""

    return squad