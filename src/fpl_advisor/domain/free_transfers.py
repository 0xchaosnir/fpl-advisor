"""Free transfers calculator - computes current FTs from history."""
from dataclasses import dataclass
from typing import List, Optional

from .rules import get_rules_engine


@dataclass
class FreeTransferState:
    """Current free transfer state."""
    free_transfers: int
    transfers_made: int
    transfer_cost: int
    chips_used: dict
    bank: int
    in_wildcard: bool = False


def calculate_free_transfers(
    entry_history: List[dict],
    entry_transfers: List[dict],
    chips_used: List[dict],
    current_gw: int,
    rules_engine=None,
) -> FreeTransferState:
    """
    Calculate free transfers by replaying history.

    Rules:
    - Start with 1 FT at GW1
    - Earn 1 FT per GW (after deadline)
    - Max 2 FTs accumulated (unless wildcard)
    - Wildcard resets FTs to 1 (or 2?) and doesn't cost FTs
    - Each transfer beyond FTs costs hit_cost_points

    Returns FreeTransferState for the current gameweek.
    """
    rules = rules_engine or get_rules_engine()
    ft_rules = rules.free_transfers

    # Start with 1 FT at GW1 (before any deadlines)
    free_transfers = 1
    total_cost = 0

    # Track wildcard usage
    wc_gws = set()
    for chip in chips_used:
        if chip["name"] in ("wildcard", "wildcard2"):
            wc_gws.add(chip["event"])

    # Replay gameweeks up to current_gw
    for gw in range(1, current_gw + 1):
        # Check if wildcard played this GW (before earning FT)
        if gw in wc_gws:
            # Wildcard resets free transfers
            free_transfers = ft_rules.max_accumulated  # Usually 2
        elif free_transfers < ft_rules.max_accumulated:
            # Earn 1 FT per GW (after deadline passes)
            free_transfers = min(ft_rules.max_accumulated, free_transfers + 1)

        # Count transfers made this GW
        gw_transfers = [t for t in entry_transfers if t["event"] == gw]
        if gw_transfers:
            if free_transfers >= len(gw_transfers):
                free_transfers -= len(gw_transfers)
            else:
                # Pay for extra transfers
                extra = len(gw_transfers) - free_transfers
                total_cost += extra * ft_rules.hit_cost_points
                free_transfers = 0

    # Get latest bank from entry_history
    bank = 0
    for eh in entry_history:
        if eh["event"] == current_gw - 1:  # Previous GW
            bank = eh["bank"]
            break

    return FreeTransferState(
        free_transfers=free_transfers,
        transfers_made=len([t for t in entry_transfers if t["event"] <= current_gw]),
        transfer_cost=total_cost,
        chips_used={c["name"]: c["event"] for c in chips_used},
        bank=bank,
        in_wildcard=current_gw in wc_gws,
    )


def validate_against_site(calculated_ft: int, site_ft: int) -> bool:
    """Validate calculated FTs match FPL site."""
    return calculated_ft == site_ft