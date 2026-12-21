"""Pricing service - estimated sell prices and price projections."""
from dataclasses import dataclass
from typing import List, Optional

from ..data.db import Database


@dataclass
class PriceInfo:
    """Price information for a player."""
    player_id: int
    name: str
    position: str
    team: str
    buy_price: float  # price paid (tenths)
    current_price: float  # current market price (tenths)
    estimated_sell_price: float  # buy + half of rise, rounded down
    profit: float  # estimated profit/loss if sold
    price_change: float  # current - buy
    price_change_trend: str  # "rising", "falling", "stable"


@dataclass
class PricingResult:
    """Complete pricing analysis."""
    gameweek: int
    players: List[PriceInfo]
    total_portfolio_value: float
    total_estimated_sell_value: float
    total_profit: float


class PricingService:
    """Calculate estimated sell prices and track price changes."""

    def __init__(self, db: Database):
        self.db = db

    def analyze(self, gameweek: int) -> PricingResult:
        """Analyze prices for all players in squad."""
        picks = self.db.get_my_picks(gameweek)
        if not picks:
            # Try latest available GW
            for gw in range(gameweek - 1, 0, -1):
                picks = self.db.get_my_picks(gw)
                if picks:
                    break

        if not picks:
            return PricingResult(gameweek, [], 0, 0, 0)

        players = []
        total_buy = 0
        total_sell = 0

        for pick in picks:
            player = self.db.get_player(pick["player_id"])
            if not player:
                continue

            # Get buy price from transfer history
            buy_price = self._get_buy_price(pick["player_id"])
            current_price = player["now_cost"] / 10.0

            # Estimated sell price = buy + floor((current - buy) / 2)
            if current_price > buy_price:
                rise = current_price - buy_price
                estimated_sell = buy_price + (rise // 2) / 10  # floor division
            else:
                estimated_sell = current_price

            profit = estimated_sell - buy_price
            price_change = current_price - buy_price

            if price_change > 0.1:
                trend = "rising"
            elif price_change < -0.1:
                trend = "falling"
            else:
                trend = "stable"

            total_buy += buy_price
            total_sell += estimated_sell

            players.append(PriceInfo(
                player_id=pick["player_id"],
                name=f"{player['first_name']} {player['second_name']}",
                position=self._position_name(player["element_type"]),
                team=self._team_name(player["team_id"]),
                buy_price=buy_price,
                current_price=current_price,
                estimated_sell_price=estimated_sell,
                profit=profit,
                price_change=price_change,
                price_change_trend=trend,
            ))

        return PricingResult(
            gameweek=gameweek,
            players=players,
            total_portfolio_value=total_buy,
            total_estimated_sell_value=total_sell,
            total_profit=sum(p.profit for p in players),
        )

    def _get_buy_price(self, player_id: int) -> float:
        """Get buy price from transfer history (most recent purchase)."""
        transfers = self.db.fetchall(
            """SELECT in_price FROM my_transfers WHERE in_player_id = ? ORDER BY gameweek DESC LIMIT 1""",
            (player_id,)
        )
        if transfers:
            return transfers[0]["in_price"] / 10.0

        # Fallback: assume current price minus typical rise
        player = self.db.get_player(player_id)
        if player:
            return max(4.0, player["now_cost"] / 10.0 - 0.5)
        return 5.0

    def _position_name(self, element_type: int) -> str:
        return {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}.get(element_type, "UNK")

    def _team_name(self, team_id: int) -> str:
        team = self.db.fetchone("SELECT short_name FROM teams WHERE team_id = ?", (team_id,))
        return team["short_name"] if team else str(team_id)