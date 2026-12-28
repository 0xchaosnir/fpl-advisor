"""Advice service - captain, transfers, compare, chips recommendations."""
import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from ..domain.constants import NOT_AVAILABLE_STATUSES
from ..domain.captain import determine_captain, CaptainResult
from ..domain.fixtures import FixturesModel
from ..domain.minutes import MinutesModel
from ..domain.xpts import XptsEngine, PlayerXpts, SeasonAvgXptsEngine, NaiveBaseline
from ..domain.chips import ChipsService
from ..domain.rules import get_rules_engine
from ..data.db import Database, EngineDecision, EngineDecisionRepo

logger = logging.getLogger(__name__)

# Historical values (no longer used for decisions)
# XPTS_BACKTEST_MAE = 2.185, SEASON_AVG_MAE = 1.893
# USE_FALLBACK = True (previously hardcoded, now runtime-driven)


@dataclass
class CaptainOption:
    """Captain option with xPts."""
    player_id: int
    name: str
    position: str
    team: str
    xpts: float
    ci_90: Tuple[float, float]
    p_start: float
    expected_minutes: float
    is_current_captain: bool
    is_current_vc: bool
    reason: str


@dataclass
class CaptainAdvice:
    """Captain recommendation."""
    recommended: CaptainOption
    alternatives: List[CaptainOption]
    current_captain: Optional[CaptainOption]
    current_vc: Optional[CaptainOption]
    gameweek: int


@dataclass
class TransferCandidate:
    """Transfer candidate with comparison."""
    player_id: int
    name: str
    position: str
    team: str
    price: float
    xpts_next_gw: float
    xpts_5gw: float
    ci_90: Tuple[float, float]
    p_start: float
    expected_minutes: float
    confidence: str


@dataclass
class TransferComparison:
    """Comparison of out -> in transfer."""
    out_player: TransferCandidate
    in_player: TransferCandidate
    xpts_gain: float
    xpts_gain_ci: Tuple[float, float]
    hit_cost: int
    net_gain: float
    net_gain_ci: Tuple[float, float]
    valid: bool
    validation_errors: List[str]


@dataclass
class TransfersAdvice:
    """Transfer recommendations."""
    gameweek: int
    free_transfers: int
    bank: float
    candidates_out: List[TransferCandidate]  # starters to consider selling
    candidates_in: List[TransferCandidate]  # same-position replacements
    best_transfer: Optional[TransferComparison]
    no_transfer_baseline: float
    per_gw_table: List[Dict]
    reasons: List[str]


class AdviceService:
    """Generate advice for captain, transfers, etc."""

    def __init__(self, db: Database, fixtures_model: FixturesModel,
                 minutes_model: MinutesModel, xpts_engine: XptsEngine,
                 entry_id: int = 2219909):
        self.db = db
        self.fixtures = fixtures_model
        self.minutes = minutes_model
        self.rules = get_rules_engine()
        self.entry_id = entry_id

        # Select engine from DB table, fallback to XptsEngine if empty
        repo = EngineDecisionRepo(db)
        decision = repo.get_best_engine()

        if decision is None:
            # Empty cache - use XptsEngine by default (not SeasonAvg)
            # This is visible: user sees "no cache" and knows to run refresh_engine.py
            logger.warning("engine_decision table empty - using XptsEngine (run refresh_engine.py)")
            self.xpts = xpts_engine
            self.engine_metadata = {
                "engine": "xpts",
                "mae": None,
                "computed_at": None,
                "cache_status": "empty - run refresh_engine.py"
            }
            self.fallback_used = False
        else:
            # Use the winner from backtest
            if decision.engine_name == "season_avg":
                from ..domain.xpts import SeasonAvgXptsEngine
                self.xpts = SeasonAvgXptsEngine(db, fixtures_model, minutes_model)
            elif decision.engine_name == "season_avg_naive":
                from ..domain.xpts import NaiveBaseline
                self.xpts = NaiveBaseline(db, 'season_avg')
            else:
                self.xpts = xpts_engine

            self.engine_metadata = {
                "engine": decision.engine_name,
                "mae": decision.mae,
                "computed_at": decision.computed_at,
                "git_sha": decision.git_sha,
                "cache_status": "populated"
            }
            self.fallback_used = decision.engine_name != "xpts"

    def _is_available(self, player_row: dict) -> bool:
        """True if player is fit enough to be recommended.
        Mirrors free_hit.py:310-318 pattern."""
        chance = player_row.get("chance_of_playing_next_round")
        if chance is not None:
            return chance >= 75
        # NULL chance -> status proxy
        status = player_row.get("status", "u")
        return status not in NOT_AVAILABLE_STATUSES

    def get_engine_info(self) -> str:
        """Get a human-readable engine info string for output."""
        info = self.engine_metadata
        if "empty" in info.get("cache_status", ""):
            return "engine: xpts (no cache — refresh_engine.py not run)"
        else:
            return (f"engine: {info['engine']} (mae={info['mae']:.3f}, "
                    f"computed_at={info['computed_at']})")

    def get_captain_advice(self, gameweek: int) -> CaptainAdvice:
        """Get captain recommendation for a gameweek."""
        # Get current squad - try target GW, fallback to latest available non-FH
        picks = self.db.get_my_picks(gameweek)
        if not picks:
            # Find latest GW with picks, skipping Free Hit GWs
            for gw in range(gameweek - 1, 0, -1):
                # Check if this GW was a Free Hit
                my_gw = self.db.get_my_gw(gw)
                if my_gw and my_gw.get("chip") == "freehit":
                    continue
                picks = self.db.get_my_picks(gw)
                if picks:
                    break

        starters = [p for p in picks if p["slot"] <= 11]

        # Get live minutes (for current GW) or predictions (for future GW)
        # For now, use minutes model predictions
        live_minutes = {}
        for p in picks:
            pred = self.minutes.predict(p["player_id"], gameweek, backtest_mode=False)
            live_minutes[p["player_id"]] = int(pred.expected_minutes_total)

        # Determine current captain/VC
        captain_result = determine_captain(
            starters, live_minutes, None, self.rules
        )

        # Evaluate each starter as captain option
        options = []
        for starter in starters:
            pid = starter["player_id"]
            player = self.db.get_player(pid)
            if not player:
                continue

            # Filter injured players from captain alternatives
            if not self._is_available(player):
                continue

            pred = self.minutes.predict(pid, gameweek, backtest_mode=False)
            xpts_est = self.xpts.predict_player_gw(pid, gameweek)

            options.append(CaptainOption(
                player_id=pid,
                name=f"{player['first_name']} {player['second_name']}",
                position=self._position_name(player["element_type"]),
                team=self._team_name(player["team_id"]),
                xpts=xpts_est.mean,
                ci_90=xpts_est.ci_90,
                p_start=pred.p_start,
                expected_minutes=pred.expected_minutes,
                is_current_captain=starter.get("is_captain", False),
                is_current_vc=starter.get("is_vice_captain", False),
                reason="captain" if starter.get("is_captain") else ("vice_captain" if starter.get("is_vice_captain") else "starter"),
            ))

        # Sort by xPts descending
        options.sort(key=lambda o: o.xpts, reverse=True)

        # Recommended is top option
        recommended = options[0] if options else None

        # Current captain info
        current_captain = None
        current_vc = None
        for p in starters:
            player = self.db.get_player(p["player_id"])
            if p.get("is_captain"):
                pred = self.minutes.predict(p["player_id"], gameweek, backtest_mode=False)
                xpts_est = self.xpts.predict_player_gw(p["player_id"], gameweek)
                current_captain = CaptainOption(
                    player_id=p["player_id"],
                    name=f"{player['first_name']} {player['second_name']}",
                    position=self._position_name(player["element_type"]),
                    team=self._team_name(player["team_id"]),
                    xpts=xpts_est.mean,
                    ci_90=xpts_est.ci_90,
                    p_start=pred.p_start,
                    expected_minutes=pred.expected_minutes,
                    is_current_captain=True,
                    is_current_vc=False,
                    reason="current_captain",
                )
            elif p.get("is_vice_captain"):
                pred = self.minutes.predict(p["player_id"], gameweek, backtest_mode=False)
                xpts_est = self.xpts.predict_player_gw(p["player_id"], gameweek)
                current_vc = CaptainOption(
                    player_id=p["player_id"],
                    name=f"{player['first_name']} {player['second_name']}",
                    position=self._position_name(player["element_type"]),
                    team=self._team_name(player["team_id"]),
                    xpts=xpts_est.mean,
                    ci_90=xpts_est.ci_90,
                    p_start=pred.p_start,
                    expected_minutes=pred.expected_minutes,
                    is_current_captain=False,
                    is_current_vc=True,
                    reason="current_vc",
                )

        return CaptainAdvice(
            recommended=recommended,
            alternatives=options[1:4] if len(options) > 1 else [],
            current_captain=current_captain,
            current_vc=current_vc,
            gameweek=gameweek,
        )

    def get_transfer_advice(self, gameweek: int, candidate_pool: str = "auto") -> TransfersAdvice:
        """Get transfer recommendations for a gameweek."""
        # Get current squad - try target GW, fallback to latest available non-FH
        picks = self.db.get_my_picks(gameweek)
        if not picks:
            for gw in range(gameweek - 1, 0, -1):
                my_gw = self.db.get_my_gw(gw)
                if my_gw and my_gw.get("chip") == "freehit":
                    continue
                picks = self.db.get_my_picks(gw)
                if picks:
                    break

        # Bank from the single budget source of truth (latest my_gw <= GW).
        bank = self.db.current_budget(self.entry_id, gameweek).bank

        # Calculate free transfers from stored history
        ft_state = self._get_free_transfer_state(gameweek)
        free_transfers = ft_state.free_transfers

        # Get starters
        starters = [p for p in picks if p["slot"] <= 11]

        # Identify candidates out (starters with lowest xPts)
        candidates_out = []
        for starter in starters:
            pid = starter["player_id"]
            player = self.db.get_player(pid)
            if not player:
                continue

            pred = self.minutes.predict(pid, gameweek, backtest_mode=False)
            xpts_est = self.xpts.predict_player_gw(pid, gameweek)

            # Compute 5-GW sum
            xpts_5gw = sum(self.xpts.predict_player_gw(pid, gw).mean for gw in range(gameweek, min(gameweek + 5, 39)))

            candidates_out.append(TransferCandidate(
                player_id=pid,
                name=f"{player['first_name']} {player['second_name']}",
                position=self._position_name(player["element_type"]),
                team=self._team_name(player["team_id"]),
                price=player["now_cost"] / 10.0,
                xpts_next_gw=xpts_est.mean,
                xpts_5gw=xpts_5gw,
                ci_90=xpts_est.ci_90,
                p_start=pred.p_start,
                expected_minutes=pred.expected_minutes,
                confidence=xpts_est.confidence,
            ))

        # Sort by 5-GW xPts ascending (worst first)
        candidates_out.sort(key=lambda c: c.xpts_5gw)

        # Take bottom 3 as transfer-out candidates
        candidates_out = candidates_out[:3]

        # Find candidates in (same position, affordable)
        candidates_in = self._find_replacements(candidates_out, bank, gameweek)

        # Evaluate best transfer (using 5-GW xPts for decision)
        best_transfer = None
        best_net_gain = -999

        for out_cand in candidates_out:
            for in_cand in candidates_in:
                if out_cand.position != in_cand.position:
                    continue
                if in_cand.price > out_cand.price + bank:
                    continue

                comparison = self._compare_transfer(out_cand, in_cand, gameweek, free_transfers)
                if comparison.valid and comparison.net_gain > best_net_gain:
                    best_net_gain = comparison.net_gain
                    best_transfer = comparison

        # No-transfer baseline (sum of xPts for current starters over horizon)
        no_transfer_baseline = sum(
            self.xpts.predict_player_gw(s["player_id"], gameweek).mean
            for s in starters
        )

        # Per-GW table
        per_gw_table = self._build_per_gw_table(starters, gameweek)

        return TransfersAdvice(
            gameweek=gameweek,
            free_transfers=free_transfers,
            bank=bank,
            candidates_out=candidates_out,
            candidates_in=candidates_in[:10],  # top 10
            best_transfer=best_transfer,
            no_transfer_baseline=no_transfer_baseline,
            per_gw_table=per_gw_table,
            reasons=["Based on horizon xPts over 5 GWs", "Shrinkage applied for small samples"],
        )

    def _get_free_transfer_state(self, current_gw: int):
        """Get free transfer state for a gameweek from stored history."""
        from fpl_advisor.domain.free_transfers import calculate_free_transfers

        my_gw_rows = self.db.fetchall(
            "SELECT gameweek, bank, event_transfers, chip FROM my_gw WHERE gameweek < ? ORDER BY gameweek",
            (current_gw,),
        )
        entry_history = [{"event": row["gameweek"], "bank": row["bank"]} for row in my_gw_rows]

        entry_transfers = []
        for row in my_gw_rows:
            for _ in range(row["event_transfers"] or 0):
                entry_transfers.append({"event": row["gameweek"]})

        chips_used = [
            {"event": row["gameweek"], "name": row["chip"]}
            for row in my_gw_rows
            if row["chip"] is not None
        ]

        return calculate_free_transfers(entry_history, entry_transfers, chips_used, current_gw)

    def compare_players(self, out_pid: int, in_pid: int, gameweek: int,
                        free_transfers: int = 1, bank: float = 0.0) -> TransferComparison:
        """Compare two specific players for a transfer."""
        out_player = self.db.get_player(out_pid)
        in_player = self.db.get_player(in_pid)

        if not out_player or not in_player:
            return TransferComparison(
                out_player=None, in_player=None, xpts_gain=0, xpts_gain_ci=(0, 0),
                hit_cost=0, net_gain=0, net_gain_ci=(0, 0),
                valid=False, validation_errors=["Player not found"],
            )

        return self._compare_transfer(
            TransferCandidate(
                player_id=out_pid,
                name=f"{out_player['first_name']} {out_player['second_name']}",
                position=self._position_name(out_player["element_type"]),
                team=self._team_name(out_player["team_id"]),
                price=out_player["now_cost"] / 10.0,
                xpts_horizon=self.xpts.predict_player_gw(out_pid, gameweek).mean,
                ci_90=self.xpts.predict_player_gw(out_pid, gameweek).ci_90,
                p_start=self.minutes.predict(out_pid, gameweek).p_start,
                expected_minutes=self.minutes.predict(out_pid, gameweek).expected_minutes,
                confidence="medium",
            ),
            TransferCandidate(
                player_id=in_pid,
                name=f"{in_player['first_name']} {in_player['second_name']}",
                position=self._position_name(in_player["element_type"]),
                team=self._team_name(in_player["team_id"]),
                price=in_player["now_cost"] / 10.0,
                xpts_horizon=self.xpts.predict_player_gw(in_pid, gameweek).mean,
                ci_90=self.xpts.predict_player_gw(in_pid, gameweek).ci_90,
                p_start=self.minutes.predict(in_pid, gameweek).p_start,
                expected_minutes=self.minutes.predict(in_pid, gameweek).expected_minutes,
                confidence="medium",
            ),
            gameweek=gameweek,
            free_transfers=1,
        )

    def _find_replacements(self, candidates_out: List, bank: float, gameweek: int) -> List:
        """Find same-position replacements for transfer-out candidates."""
        replacements = []
        seen_player_ids = set()

        # Collect unique positions needed
        positions_needed = set(c.position for c in candidates_out)

        # Find all players of same positions not in squad
        squad_pids = {p["player_id"] for p in self.db.get_my_picks(1)}
        all_squad_pids = set()
        for gw in range(1, 15):
            for p in self.db.get_my_picks(gw):
                all_squad_pids.add(p["player_id"])

        for position in positions_needed:
            max_price = max(c.price for c in candidates_out if c.position == position) + bank

            players = self.db.fetchall(
                """SELECT * FROM players
                   WHERE element_type = ? AND now_cost <= ? AND player_id NOT IN ({})
                   ORDER BY ep_next DESC LIMIT 20""".format(
                       ','.join('?' * len(all_squad_pids)) if all_squad_pids else 'SELECT 1 WHERE 0'),
                [self._position_id(position), int(max_price * 10)] + list(all_squad_pids) if all_squad_pids else
                [self._position_id(position), int(max_price * 10)]
            )

            for p in players:
                if p["player_id"] in seen_player_ids:
                    continue
                seen_player_ids.add(p["player_id"])

                # Filter injured players from transfer targets
                if not self._is_available(p):
                    continue

                pred = self.minutes.predict(p["player_id"], gameweek, backtest_mode=False)
                xpts_est = self.xpts.predict_player_gw(p["player_id"], gameweek)

                # Compute 5-GW sum
                xpts_5gw = sum(self.xpts.predict_player_gw(p["player_id"], gw).mean for gw in range(gameweek, min(gameweek + 5, 39)))

                replacements.append(TransferCandidate(
                    player_id=p["player_id"],
                    name=f"{p['first_name']} {p['second_name']}",
                    position=self._position_name(p["element_type"]),
                    team=self._team_name(p["team_id"]),
                    price=p["now_cost"] / 10.0,
                    xpts_next_gw=xpts_est.mean,
                    xpts_5gw=xpts_5gw,
                    ci_90=xpts_est.ci_90,
                    p_start=pred.p_start,
                    expected_minutes=pred.expected_minutes,
                    confidence=xpts_est.confidence,
                ))

        # Sort by 5-GW xPts descending
        replacements.sort(key=lambda c: c.xpts_5gw, reverse=True)
        return replacements[:10]

    def _compare_transfer(self, out_cand, in_cand, gameweek: int, free_transfers: int) -> TransferComparison:
        """Compare out vs in transfer."""
        errors = []

        # Position match
        if out_cand.position != in_cand.position:
            errors.append(f"Position mismatch: {out_cand.position} vs {in_cand.position}")

        # Price check
        if in_cand.price > out_cand.price + 1.0:  # 1.0 bank placeholder
            errors.append(f"Price too high: £{in_cand.price:.1f}m > £{out_cand.price + 1.0:.1f}m")

        # Club limit
        # Would need to check squad composition

        # Hit cost
        hit_cost = 4 if free_transfers <= 0 else 0

        # xPts gain (using 5-GW for decision)
        xpts_gain = in_cand.xpts_5gw - out_cand.xpts_5gw
        xpts_gain_ci = (
            in_cand.ci_90[0] - out_cand.ci_90[1],
            in_cand.ci_90[1] - out_cand.ci_90[0],
        )

        net_gain = xpts_gain - hit_cost
        net_gain_ci = (xpts_gain_ci[0] - hit_cost, xpts_gain_ci[1] - hit_cost)

        valid = len(errors) == 0

        return TransferComparison(
            out_player=out_cand,
            in_player=in_cand,
            xpts_gain=xpts_gain,
            xpts_gain_ci=xpts_gain_ci,
            hit_cost=hit_cost,
            net_gain=net_gain,
            net_gain_ci=net_gain_ci,
            valid=valid,
            validation_errors=errors,
        )

    def _build_per_gw_table(self, starters: List, gameweek: int) -> List[Dict]:
        """Build per-GW xPts table."""
        table = []
        for gw in range(gameweek, min(gameweek + 5, 39)):
            row = {"gameweek": gw}
            total = 0
            for starter in starters:
                pid = starter["player_id"]
                est = self.xpts.predict_player_gw(pid, gw)
                row[f"p{pid}"] = round(est.mean, 1)
                total += est.mean
            row["total"] = round(total, 1)
            table.append(row)
        return table

    def _position_name(self, element_type: int) -> str:
        return {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}.get(element_type, "UNK")

    def _position_id(self, name: str) -> int:
        return {"GK": 1, "DEF": 2, "MID": 3, "FWD": 4}.get(name, 3)

    def _team_name(self, team_id: int) -> str:
        team = self.db.fetchone("SELECT short_name FROM teams WHERE team_id = ?", (team_id,))
        return team["short_name"] if team else str(team_id)

    def get_chips_advice(self, gameweek: int):
        """Get chips advice for a gameweek."""
        chips_service = ChipsService(self.db, self.fixtures, self.minutes, self.xpts)
        return chips_service.analyze(gameweek)