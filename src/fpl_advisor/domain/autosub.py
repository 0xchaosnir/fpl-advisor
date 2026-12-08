"""Auto-substitution engine."""
from dataclasses import dataclass
from typing import Dict, List, Optional

from .rules import get_rules_engine


@dataclass
class AutosubResult:
    """Result of auto-substitution."""
    final_xi: List[Dict]  # 11 starters after subs
    triggered: List[Dict]  # subs that happened: {out, in, out_slot, in_slot}
    formation_before: str
    formation_after: str
    skipped_bench: List[Dict]  # bench players skipped (0 mins)
    bench_order: List[int]  # bench slots in priority order


def count_formation(players: List[Dict]) -> Dict[str, int]:
    """Count positions in a list of players."""
    counts = {"GK": 0, "DEF": 0, "MID": 0, "FWD": 0}
    for p in players:
        et = p.get("element_type", 0)
        if et == 1:
            counts["GK"] += 1
        elif et == 2:
            counts["DEF"] += 1
        elif et == 3:
            counts["MID"] += 1
        elif et == 4:
            counts["FWD"] += 1
    return counts


def formation_str(counts: Dict[str, int]) -> str:
    """Format formation as string."""
    return f"{counts['DEF']}-{counts['MID']}-{counts['FWD']}"


def is_legal_formation(counts: Dict[str, int], rules) -> bool:
    """Check if formation meets minimum requirements."""
    squad_rules = rules.squad
    return (
        counts["GK"] >= squad_rules.formation_min["gk"] and
        counts["DEF"] >= squad_rules.formation_min["def"] and
        counts["MID"] >= squad_rules.formation_min["mid"] and
        counts["FWD"] >= squad_rules.formation_min["fwd"]
    )


def apply_autosubs(
    starters: List[Dict],
    bench: List[Dict],
    live_minutes: Dict[int, int],  # player_id -> minutes
    rules_engine=None,
) -> AutosubResult:
    """
    Apply auto-substitution rules.

    Rules:
    1. GK: starter with 0 mins replaced only by bench GK
    2. Outfield: replaced in bench priority order, only if legal formation results
    3. Bench player with 0 mins is skipped; try next priority
    4. No legal sub: 0-minute starter stays and scores 0
    5. Timing: starter subbed only after his match is finished

    Returns AutosubResult with final XI and details.
    """
    rules = rules_engine or get_rules_engine()

    # Track substitutions
    triggered = []
    skipped_bench = []

    # Build starters by slot (1-11)
    starters_by_slot = {s["slot"]: s for s in starters}

    # Bench in priority order (slots 12-15)
    bench_sorted = sorted(bench, key=lambda b: b["slot"])
    bench_order = [b["slot"] for b in bench_sorted]

    # Formation before
    formation_before = formation_str(count_formation(starters))

    # Track which bench players used
    bench_used = set()

    for starter in starters:
        pid = starter["player_id"]
        minutes = live_minutes.get(pid, 0)

        if minutes > 0:
            continue  # Starter played, no sub needed

        starter_slot = starter["slot"]
        starter_type = starter.get("element_type", 0)

        # Find replacement
        replacement = None
        replacement_slot = None

        if starter_type == 1:  # GK
            # Only bench GK can replace
            for bench_player in bench_sorted:
                if bench_player["slot"] in bench_used:
                    continue
                if bench_player.get("element_type", 0) == 1:
                    # Check if bench GK has minutes > 0
                    bp_minutes = live_minutes.get(bench_player["player_id"], 0)
                    if bp_minutes == 0:
                        skipped_bench.append({
                            "player_id": bench_player["player_id"],
                            "slot": bench_player["slot"],
                            "reason": "0 minutes"
                        })
                        continue
                    replacement = bench_player
                    replacement_slot = bench_player["slot"]
                    break
        else:  # Outfield
            # Try bench in priority order
            for bench_player in bench_sorted:
                if bench_player["slot"] in bench_used:
                    continue
                if bench_player.get("element_type", 0) == 1:
                    continue  # GK never replaces outfield

                # Check if bench player has minutes
                bp_minutes = live_minutes.get(bench_player["player_id"], 0)
                if bp_minutes == 0:
                    skipped_bench.append({
                        "player_id": bench_player["player_id"],
                        "slot": bench_player["slot"],
                        "reason": "0 minutes"
                    })
                    continue

                # Test if formation would be legal after sub
                test_starters = [s for s in starters if s["player_id"] != pid]
                test_starters.append(bench_player)
                test_counts = count_formation(test_starters)

                if is_legal_formation(test_counts, rules):
                    replacement = bench_player
                    replacement_slot = bench_player["slot"]
                    break
                else:
                    # Would make formation illegal, try next
                    continue

        if replacement:
            # Apply substitution
            bench_used.add(replacement_slot)
            del starters_by_slot[starter_slot]
            starters_by_slot[replacement_slot] = {
                **replacement,
                "slot": starter_slot,  # Takes starter's slot in XI
                "original_slot": replacement_slot,
                "autosub_in": True,
            }
            triggered.append({
                "out_player": starter["player_id"],
                "out_slot": starter_slot,
                "in_player": replacement["player_id"],
                "in_slot": replacement_slot,
            })
        else:
            # No legal sub - starter stays with 0 points
            pass

    # Build final XI
    final_xi = [starters_by_slot[i] for i in range(1, 12) if i in starters_by_slot]

    formation_after = formation_str(count_formation(final_xi))

    return AutosubResult(
        final_xi=final_xi,
        triggered=triggered,
        formation_before=formation_before,
        formation_after=formation_after,
        skipped_bench=skipped_bench,
        bench_order=bench_order,
    )