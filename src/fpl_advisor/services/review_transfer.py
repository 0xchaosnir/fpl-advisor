"""Review transfer service - hindsight analysis of past transfers."""
from dataclasses import dataclass
from typing import List, Optional

from ..data.db import Database
from ..domain.xpts import XptsEngine


@dataclass
class TransferReview:
    """Review of a single transfer."""
    gameweek: int
    out_player_id: int
    out_name: str
    in_player_id: int
    in_name: str
    out_xpts_5gw: float  # xPts over next 5 GWs for out
    in_xpts_5gw: float   # xPts over next 5 GWs for in
    xpts_diff: float     # in - out
    hit_cost: int        # points cost
    net_gain: float      # xPts diff - hit cost
    actual_out_points: int  # actual points out player scored in next 5 GWs
    actual_in_points: int   # actual points in player scored
    verdict: str  # "good", "bad", "neutral"


@dataclass
class ReviewTransferResult:
    """Complete transfer review."""
    gameweek: int
    transfers: List[TransferReview]
    total_xpts_gain: float
    total_actual_gain: int
    overall_verdict: str  # "good", "bad", "mixed"


class ReviewTransferService:
    """Analyze past transfers with hindsight."""

    def __init__(
        self,
        db: Database,
        xpts_engine: XptsEngine,
    ):
        self.db = db
        self.xpts = xpts_engine

    def review(self, gameweek: int, horizon: int = 5) -> ReviewTransferResult:
        """Review transfers made at/after a gameweek over the next horizon GWs."""
        # Get transfers from this GW onwards
        transfers = self.db.fetchall(
            """SELECT * FROM my_transfers WHERE gameweek >= ? ORDER BY gameweek""",
            (gameweek,)
        )

        if not transfers:
            return ReviewTransferResult(gameweek, [], 0, 0, "no_transfers")

        reviews = []
        total_xpts_gain = 0
        total_actual_gain = 0

        for t in transfers:
            # Only review if we have enough future GWs
            future_gws = list(range(t["gameweek"] + 1, min(t["gameweek"] + 1 + horizon, 39)))
            if len(future_gws) < horizon:
                continue

            out_pid = t["out_player_id"]
            in_pid = t["in_player_id"]

            # Get xPts projections at time of transfer
            out_horizon = self.xpts.predict_horizon(out_pid, t["gameweek"])
            in_horizon = self.xpts.predict_horizon(in_pid, t["gameweek"])

            # Get actual points scored in future GWs
            out_actual = 0
            in_actual = 0
            for gw in future_gws:
                out_stats = self.db.get_player_gw(out_pid, gw)
                in_stats = self.db.get_player_gw(in_pid, gw)
                if out_stats:
                    out_actual += out_stats.get("points", 0)
                if in_stats:
                    in_actual += in_stats.get("points", 0)

            xpts_diff = in_horizon.total_mean - out_horizon.total_mean
            actual_diff = in_actual - out_actual
            hit_cost = t["in_price"] - t["out_price"]  # placeholder

            total_xpts_gain += xpts_diff
            total_actual_gain += actual_diff

            if actual_diff > 2:
                verdict = "good"
            elif actual_diff < -2:
                verdict = "bad"
            else:
                verdict = "neutral"

            reviews.append(TransferReview(
                gameweek=t["gameweek"],
                out_player_id=out_pid,
                out_name=self._get_name(out_pid),
                in_player_id=in_pid,
                in_name=self._get_name(in_pid),
                out_xpts_5gw=out_horizon.total_mean,
                in_xpts_5gw=in_horizon.total_mean,
                xpts_diff=xpts_diff,
                hit_cost=hit_cost,
                net_gain=xpts_diff - (hit_cost if hit_cost > 0 else 0),
                actual_out_points=out_actual,
                actual_in_points=in_actual,
                verdict=verdict,
            ))

        overall = "good" if total_actual_gain > 2 else ("bad" if total_actual_gain < -2 else "mixed")

        return ReviewTransferResult(
            gameweek=gameweek,
            transfers=reviews,
            total_xpts_gain=total_xpts_gain,
            total_actual_gain=total_actual_gain,
            overall_verdict=overall,
        )

    def _get_name(self, player_id: int) -> str:
        player = self.db.get_player(player_id)
        if player:
            return f"{player['first_name']} {player['second_name']}"
        return f"Player {player_id}"