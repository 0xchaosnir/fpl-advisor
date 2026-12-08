"""Unit tests for invariant validators."""
import pytest

from fpl_advisor.data.db import Database
from fpl_advisor.errors import FixtureError, SquadError
from fpl_advisor.validate.invariants import InvariantValidator


@pytest.fixture
def validator(db: Database) -> InvariantValidator:
    return InvariantValidator(db)


@pytest.fixture
def populated_teams(db: Database):
    """Insert minimal teams."""
    for i in range(1, 21):
        db.upsert_team({
            "id": i,
            "name": f"Team {i}",
            "short_name": f"T{i}",
        })


def insert_player(db: Database, player_id: int, team_id: int, element_type: int):
    db.upsert_player({
        "id": player_id,
        "first_name": "Test",
        "second_name": f"Player{player_id}",
        "web_name": f"P{player_id}",
        "team": team_id,
        "element_type": element_type,
        "now_cost": 50,
        "status": "a",
    })


def insert_fixture(db: Database, fixture_id: int, gw: int, home: int, away: int):
    db.upsert_fixture({
        "id": fixture_id,
        "code": 0,
        "event": gw,
        "kickoff_time": "2026-12-05T12:00:00Z",
        "team_h": home,
        "team_a": away,
        "finished": True,
    })


# --- Fixture invariants ---


class TestFixtureInvariants:
    def test_same_team_home_and_away_raises(self, validator, db, populated_teams):
        insert_fixture(db, 1, 14, 1, 1)  # Team 1 vs itself
        with pytest.raises(FixtureError, match="home and away team are the same"):
            validator.validate_fixtures()

    def test_team_playing_same_opponent_twice_raises(self, validator, db, populated_teams):
        insert_fixture(db, 1, 14, 1, 2)
        insert_fixture(db, 2, 14, 2, 1)  # Same opponent, reversed
        with pytest.raises(FixtureError, match="same opponent"):
            validator.validate_fixtures()

    def test_genuine_double_gw_is_warning(self, validator, db, populated_teams):
        insert_fixture(db, 1, 14, 1, 2)
        insert_fixture(db, 2, 14, 1, 3)  # Team 1 plays two different opponents
        warnings = validator.validate_fixtures()
        assert len(warnings) == 1
        assert "double gameweek" in warnings[0]

    def test_valid_fixtures_pass(self, validator, db, populated_teams):
        insert_fixture(db, 1, 14, 1, 2)
        insert_fixture(db, 2, 14, 3, 4)
        warnings = validator.validate_fixtures()
        assert warnings == []

    def test_double_gw_both_teams_warned(self, validator, db, populated_teams):
        insert_fixture(db, 1, 14, 1, 2)
        insert_fixture(db, 2, 14, 1, 3)
        insert_fixture(db, 3, 14, 4, 2)  # Team 2 also has a double
        warnings = validator.validate_fixtures()
        assert len(warnings) == 2


# --- Squad invariants ---


class TestSquadInvariants:
    def make_legal_squad(self, db, gw=14):
        """Insert a legal 15-player squad: 2 GK, 5 DEF, 5 MID, 3 FWD, max 3 per club."""
        # Starters: 1 GK, 4 DEF, 4 MID, 2 FWD
        # Bench: 1 GK, 1 DEF, 1 MID, 1 FWD
        picks = [
            # (slot, player_id, team_id, element_type, multiplier, is_captain, is_vice)
            (1, 101, 1, 1, 1, False, False),   # GK starter
            (2, 102, 2, 2, 1, False, False),   # DEF
            (3, 103, 3, 2, 1, False, False),   # DEF
            (4, 104, 4, 2, 1, False, False),   # DEF
            (5, 105, 5, 2, 1, False, False),   # DEF
            (6, 106, 6, 3, 1, False, False),   # MID
            (7, 107, 7, 3, 1, False, False),   # MID
            (8, 108, 8, 3, 1, False, False),   # MID
            (9, 109, 9, 3, 1, False, False),   # MID
            (10, 110, 10, 4, 2, True, False),  # FWD captain
            (11, 111, 11, 4, 1, False, True),  # FWD vice
            (12, 112, 12, 1, 0, False, False),  # GK bench
            (13, 113, 13, 2, 0, False, False),  # DEF bench
            (14, 114, 14, 3, 0, False, False),  # MID bench
            (15, 115, 15, 4, 0, False, False),  # FWD bench
        ]
        for slot, pid, team_id, etype, mult, is_c, is_vc in picks:
            insert_player(db, pid, team_id, etype)
            db.upsert_my_pick({
                "gameweek": gw,
                "slot": slot,
                "player_id": pid,
                "multiplier": mult,
                "is_captain": is_c,
                "is_vice_captain": is_vc,
            })
        # Insert a matching my_gw value so cost check passes
        db.upsert_my_gw({
            "gameweek": gw, "points": 50, "transfers_cost": 0, "bank": 10,
            "value": 750,  # 15 players x 50 tenths
            "rank": 1, "overall_rank": 1, "total_points": 50,
            "event_transfers": 0, "points_on_bench": 0,
        })

    def test_no_picks_raises(self, validator, db, populated_teams):
        with pytest.raises(SquadError, match="No picks found"):
            validator.validate_squad(14)

    def test_wrong_player_count_raises(self, validator, db, populated_teams):
        for slot in range(1, 11):
            insert_player(db, 100 + slot, slot, 3)
            db.upsert_my_pick({
                "gameweek": 14, "slot": slot, "player_id": 100 + slot,
                "multiplier": 1, "is_captain": False, "is_vice_captain": False,
            })
        with pytest.raises(SquadError, match="Expected 15 picks"):
            validator.validate_squad(14)

    def test_duplicate_players_raises(self, validator, db, populated_teams):
        insert_player(db, 101, 1, 1)
        for slot in range(1, 16):
            db.upsert_my_pick({
                "gameweek": 14, "slot": slot, "player_id": 101,
                "multiplier": 1, "is_captain": False, "is_vice_captain": False,
            })
        with pytest.raises(SquadError, match="Duplicate players"):
            validator.validate_squad(14)

    def test_missing_player_raises(self, validator, db, populated_teams):
        # Picks reference players whose rows are deleted after insertion,
        # simulating a missing player in the database
        for slot in range(1, 16):
            pid = 900 + slot
            insert_player(db, pid, slot, 3)
            db.upsert_my_pick({
                "gameweek": 14, "slot": slot, "player_id": pid,
                "multiplier": 1, "is_captain": False, "is_vice_captain": False,
            })
        # Delete the players to simulate missing data (picks first, FK constraint)
        with db._conn() as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DELETE FROM players WHERE player_id >= 900")
            conn.commit()
        with pytest.raises(SquadError, match="not found in database"):
            validator.validate_squad(14)

    def test_illegal_formation_no_gk_raises(self, validator, db, populated_teams):
        # 11 starters, no GK among them
        positions = [2, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4]  # 5 DEF, 4 MID, 2 FWD
        for slot, etype in enumerate(positions, 1):
            insert_player(db, 100 + slot, slot, etype)
            db.upsert_my_pick({
                "gameweek": 14, "slot": slot, "player_id": 100 + slot,
                "multiplier": 1, "is_captain": False, "is_vice_captain": False,
            })
        # Fill bench to 15
        for slot in range(12, 16):
            insert_player(db, 100 + slot, slot, 1)
            db.upsert_my_pick({
                "gameweek": 14, "slot": slot, "player_id": 100 + slot,
                "multiplier": 0, "is_captain": False, "is_vice_captain": False,
            })
        with pytest.raises(SquadError, match="need at least 1 GK"):
            validator.validate_squad(14)

    def test_club_limit_exceeded_raises(self, validator, db, populated_teams):
        # 4 players from team 1
        picks = [
            (1, 101, 1, 1), (2, 102, 1, 2), (3, 103, 1, 2),
            (4, 104, 1, 2),  # 4th player from team 1
            (5, 105, 2, 2),
            (6, 106, 3, 3), (7, 107, 4, 3), (8, 108, 5, 3), (9, 109, 6, 3),
            (10, 110, 7, 4), (11, 111, 8, 4),
            (12, 112, 9, 1), (13, 113, 10, 2), (14, 114, 11, 3), (15, 115, 12, 4),
        ]
        for slot, pid, team_id, etype in picks:
            insert_player(db, pid, team_id, etype)
            db.upsert_my_pick({
                "gameweek": 14, "slot": slot, "player_id": pid,
                "multiplier": 1, "is_captain": False, "is_vice_captain": False,
            })
        with pytest.raises(SquadError, match="club limit exceeded"):
            validator.validate_squad(14)

    def test_legal_squad_passes(self, validator, db, populated_teams):
        self.make_legal_squad(db)
        warnings = validator.validate_squad(14)
        assert warnings == []

    def test_cost_mismatch_warns(self, validator, db, populated_teams):
        self.make_legal_squad(db)
        # Overwrite value with a wrong number
        db.upsert_my_gw({
            "gameweek": 14, "points": 50, "transfers_cost": 0, "bank": 10,
            "value": 999,
            "rank": 1, "overall_rank": 1, "total_points": 50,
            "event_transfers": 0, "points_on_bench": 0,
        })
        warnings = validator.validate_squad(14)
        assert any("Squad cost" in w and "entry_history.value" in w for w in warnings)