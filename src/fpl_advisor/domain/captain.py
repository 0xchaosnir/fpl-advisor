"""Captain engine - handles captain and vice-captain logic."""
from dataclasses import dataclass
from typing import Dict, Optional

from .rules import get_rules_engine


@dataclass
class CaptainResult:
    """Result of captain determination."""
    effective_captain: Optional[int]  # player_id
    multiplier: int  # 1 (no captain), 2 (normal), 3 (triple captain)
    fallback_used: bool
    reason: str  # "c_played", "c_zero_vc_promoted", "both_zero"
    is_triple_captain: bool = False


def determine_captain(
    starters: list[dict],
    live_minutes: dict[int, int],
    chip: Optional[str] = None,
    rules_engine=None,
) -> CaptainResult:
    """
    Determine effective captain and multiplier.

    Rules:
    - If C plays >0 minutes: C is captain (x2, or x3 with TC chip)
    - If C plays 0 minutes: VC becomes captain (x2, or x3 with TC chip if vc_inherits_chip_multiplier)
    - If both C and VC play 0 minutes: no captain (x1 for everyone)
    - If no C/VC assigned: no captain (shouldn't happen in valid squad)

    Returns CaptainResult with effective captain, multiplier, and reason.
    """
    rules = rules_engine or get_rules_engine()

    # Find captain and vice-captain
    captain = None
    vice_captain = None

    for s in starters:
        if s.get("is_captain"):
            captain = s
        elif s.get("is_vice_captain"):
            vice_captain = s

    if not captain:
        return CaptainResult(
            effective_captain=None,
            multiplier=1,
            fallback_used=False,
            reason="no_captain",
        )

    cap_minutes = live_minutes.get(captain["player_id"], 0)

    # Check for triple captain chip
    is_tc = chip == "3xc" or chip == "triplecaptain"

    if cap_minutes > 0:
        # Captain played
        multiplier = 3 if is_tc else 2
        return CaptainResult(
            effective_captain=captain["player_id"],
            multiplier=multiplier,
            fallback_used=False,
            reason="c_played",
            is_triple_captain=is_tc,
        )

    # Captain played 0 minutes, check VC
    if vice_captain:
        vc_minutes = live_minutes.get(vice_captain["player_id"], 0)

        if vc_minutes > 0:
            # VC played, gets captaincy
            if is_tc and rules.captain.vc_inherits_chip_multiplier:
                multiplier = 3
            else:
                multiplier = 2
            return CaptainResult(
                effective_captain=vice_captain["player_id"],
                multiplier=multiplier,
                fallback_used=True,
                reason="c_zero_vc_promoted",
                is_triple_captain=is_tc,
            )

    # Both captain and VC played 0 (or no VC)
    return CaptainResult(
        effective_captain=None,
        multiplier=1,
        fallback_used=vice_captain is not None,
        reason="both_zero",
        is_triple_captain=is_tc,
    )


def get_captain_multiplier(
    player_id: int,
    captain_result: CaptainResult,
) -> int:
    """Get multiplier for a specific player based on captain result."""
    if captain_result.effective_captain == player_id:
        return captain_result.multiplier
    return 1