"""Unit tests for single source of truth current_budget()."""
import pytest

from fpl_advisor.data.db import Database


def seed_my_gw(db: Database, gw: int, bank: int, value: int) -> None:
    db.upsert_my_gw({
        "gameweek": gw, "points": 50, "transfers_cost": 0,
        "bank": bank, "value": value,
        "rank": 1, "overall_rank": 1, "total_points": 50,
        "event_transfers": 0, "points_on_bench": 0,
    })


def seed_squad(db: Database, gw: int, players: list[tuple[int, int, int]]) -> None:
    """players: (player_id, element_type, now_cost_tenths)."""
    for i in range(1, 21):
        db.upsert_team({"id": i, "name": f"T{i}", "short_name": f"T{i}"})
    for idx, (pid, etype, cost) in enumerate(players):
        db.upsert_player({
            "id": pid, "first_name": "Test", "second_name": f"P{pid}",
            "web_name": f"P{pid}", "team": (idx % 20) + 1,
            "element_type": etype, "now_cost": cost, "status": "a",
        })
        db.upsert_my_pick({
            "gameweek": gw, "slot": idx + 1, "player_id": pid,
            "multiplier": 0, "is_captain": False, "is_vice_captain": False,
        })


def test_budget_gw14(db: Database):
    """GW14: raw bank=10, value=1037 (tenths) -> 1.0 / 102.7 / 103.7."""
    seed_my_gw(db, 14, bank=10, value=1037)
    b = db.current_budget(2219909, 14)
    assert b.bank == 1.0
    assert abs(b.squad_value - 102.7) < 0.01
    assert abs(b.total - 103.7) < 0.01
    assert b.source_gw == 14


def test_budget_gw7(db: Database):
    """GW7: raw bank=13, value=1018 -> 1.3 / 100.5 / 101.8."""
    seed_my_gw(db, 7, bank=13, value=1018)
    b = db.current_budget(2219909, 7)
    assert b.bank == 1.3
    assert abs(b.squad_value - 100.5) < 0.01
    assert abs(b.total - 101.8) < 0.01
    assert b.source_gw == 7


def test_budget_latest_at_or_before(db: Database):
    """as_of past the latest row resolves to that row (GW15 -> GW14)."""
    seed_my_gw(db, 14, bank=10, value=1037)
    b = db.current_budget(2219909, 15)
    assert b.source_gw == 14
    assert abs(b.total - 103.7) < 0.01


def test_budget_invariant(db: Database):
    """total == bank + squad_value and total >= bank for varied rows."""
    for gw, (bank, value) in enumerate([(0, 1000), (28, 1005), (49, 1007), (13, 1018)], start=1):
        seed_my_gw(db, gw, bank=bank, value=value)
    for gw in (1, 2, 3, 4):
        b = db.current_budget(2219909, gw)
        assert abs(b.total - (b.bank + b.squad_value)) < 0.01
        assert b.total >= b.bank


def test_budget_sanity(db: Database):
    """squad_value within 15% of SUM(now_cost) over the GW14 picks."""
    # 15 players summing to 1027 tenths (£102.7m), matching GW14 implied value.
    costs = [70, 60, 60, 60, 60, 80, 70, 95, 64, 68, 71, 45, 51, 53, 61]
    seed_squad(db, 14, [(100 + i, (i % 4) + 1, costs[i]) for i in range(15)])
    seed_my_gw(db, 14, bank=10, value=1037)
    b = db.current_budget(2219909, 14)
    sum_cost = sum(
        db.get_player(p["player_id"])["now_cost"] for p in db.get_my_picks(14)
    ) / 10.0
    ratio = b.squad_value / sum_cost
    assert 0.85 <= ratio <= 1.15


def test_budget_missing_raises(db: Database):
    """No row at or before as_of_gw -> ValueError, never a silent 0."""
    with pytest.raises(ValueError):
        db.current_budget(2219909, 14)
