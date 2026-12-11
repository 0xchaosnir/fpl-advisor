"""Unit tests for assert_gw_complete (Phase A4)."""
import pytest

from fpl_advisor.data.db import Database
from fpl_advisor.validate.invariants import assert_gw_complete


def seed_teams(db: Database) -> None:
    for i in range(1, 21):
        db.upsert_team({"id": i, "name": f"Team {i}", "short_name": f"T{i}"})


def seed_fixture(db: Database, fid: int, gw: int, home: int, away: int) -> None:
    db.upsert_fixture({
        "id": fid, "code": fid, "event": gw,
        "kickoff_time": "2026-12-05T12:00:00Z",
        "team_h": home, "team_a": away, "finished": True,
    })


def test_assert_gw_complete_pass(db: Database):
    """10 fixtures / 20 teams / 10 home / 10 away -> no raise."""
    seed_teams(db)
    for i in range(10):
        seed_fixture(db, 100 + i, 15, home=2 * i + 1, away=2 * i + 2)
    assert_gw_complete(db, 15)  # must not raise


def test_assert_gw_complete_fewer_than_20(db: Database):
    """9 fixtures / 18 teams -> raises with actual counts."""
    seed_teams(db)
    for i in range(9):
        seed_fixture(db, 100 + i, 15, home=2 * i + 1, away=2 * i + 2)
    with pytest.raises(RuntimeError, match=r"GW15 fixtures incomplete: 18 distinct teams, 9 home / 9 away"):
        assert_gw_complete(db, 15)


def test_assert_gw_complete_home_only(db: Database):
    """Partial-import bug: 10 distinct homes, away all one team -> raises."""
    seed_teams(db)
    for i in range(10):
        seed_fixture(db, 100 + i, 15, home=i + 1, away=1)
    with pytest.raises(RuntimeError, match=r"GW15 fixtures incomplete:"):
        assert_gw_complete(db, 15)


def test_assert_gw_complete_team_twice(db: Database):
    """11 fixtures, one team appears twice as home -> raises."""
    seed_teams(db)
    # 10 normal fixtures covering teams 1-20
    for i in range(10):
        seed_fixture(db, 100 + i, 15, home=2 * i + 1, away=2 * i + 2)
    # Extra fixture re-using team 1 at home
    seed_fixture(db, 200, 15, home=1, away=3)
    with pytest.raises(RuntimeError, match=r"GW15 fixtures incomplete:"):
        assert_gw_complete(db, 15)


def test_plan_captain_refuses_incomplete(db: Database):
    """Plan path must refuse before advice: assert + CLI wiring contract.

    Simulates the guard the CLI applies at the top of `plan`: with an
    incomplete GW seeded, assert_gw_complete raises RuntimeError with the
    refusal message, so no recommendation can be produced.
    """
    seed_teams(db)
    for i in range(9):
        seed_fixture(db, 100 + i, 15, home=2 * i + 1, away=2 * i + 2)
    with pytest.raises(RuntimeError, match=r"Refusing to plan on partial data"):
        assert_gw_complete(db, 15)
