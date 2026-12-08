"""Unit tests for score reconciliation."""
import pytest

from fpl_advisor.data.db import Database
from fpl_advisor.errors import ReconciliationError
from fpl_advisor.validate.reconcile import Reconciler


@pytest.fixture
def reconciler(db: Database) -> Reconciler:
    return Reconciler(db)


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


def insert_player_gw(db: Database, player_id: int, gw: int, points: int, minutes: int = 90):
    db.upsert_player_gw({
        "player_id": player_id,
        "gameweek": gw,
        "minutes": minutes,
        "started": minutes > 0,
        "points": points,
        "goals": 0, "assists": 0, "clean_sheets": 0, "saves": 0,
        "bonus": 0, "bps": 0,
        "defensive_contribution": 0,
        "goals_conceded": 0, "own_goals": 0,
        "penalties_saved": 0, "penalties_missed": 0,
        "yellow_cards": 0, "red_cards": 0,
    })


def populate_teams(db: Database):
    """Insert 20 teams."""
    for i in range(1, 21):
        db.upsert_team({
            "id": i, "name": f"Team {i}", "short_name": f"T{i}",
        })


class TestReconcile:
    def build_squad(self, db, gw=14, official_points=None, transfers_cost=0, bench_boost=False):
        populate_teams(db)
        """Build a 15-player squad with points."""
        # Starters with points (slot 10 is captain with 12 pts * 2 = 24)
        # 10+5+2+0+0+6+3+0+0+12+8 = 46 base, captain doubles 12 -> +12 = 58
        starter_points = [10, 5, 2, 0, 0, 6, 3, 0, 0, 12, 8]  # Sum = 46
        for slot in range(1, 12):
            pid = 100 + slot
            etype = {1: 1, 2: 2, 3: 3, 4: 4}.get(((slot - 1) // 3) + 1, 3) if slot > 1 else 1
            insert_player(db, pid, slot, etype)
            insert_player_gw(db, pid, gw, starter_points[slot - 1])
            multiplier = 2 if slot == 10 else 1  # Player 110 is captain
            db.upsert_my_pick({
                "gameweek": gw, "slot": slot, "player_id": pid,
                "multiplier": multiplier,
                "is_captain": slot == 10,
                "is_vice_captain": slot == 11,
            })
        # Bench
        for slot in range(12, 16):
            pid = 100 + slot
            etype = 1 if slot == 12 else (2 if slot == 13 else (3 if slot == 14 else 4))
            insert_player(db, pid, slot, etype)
            insert_player_gw(db, pid, gw, 5)
            db.upsert_my_pick({
                "gameweek": gw, "slot": slot, "player_id": pid,
                "multiplier": 0, "is_captain": False, "is_vice_captain": False,
            })

        # Starter points total: 10+5+2+0+0+6+3+0+0+12+8 = 46, captain (slot 10) 12*2 = +12 => 58
        if official_points is None:
            official_points = 58 - transfers_cost

        db.upsert_my_gw({
            "gameweek": gw, "points": official_points,
            "transfers_cost": transfers_cost, "bank": 10, "value": 750,
            "rank": 1, "overall_rank": 1, "total_points": official_points,
            "event_transfers": 0, "points_on_bench": 20,
        })

    def test_matching_points_passes(self, reconciler, db):
        self.build_squad(db)
        result = reconciler.reconcile_gameweek(14)
        assert result.matches
        assert result.computed_points == 58
        assert result.official_points == 58

    def test_transfer_cost_subtracted(self, reconciler, db):
        self.build_squad(db, transfers_cost=4)
        result = reconciler.reconcile_gameweek(14)
        assert result.computed_points == 54
        assert result.official_points == 54

    def test_mismatch_raises(self, reconciler, db):
        self.build_squad(db, official_points=99)
        with pytest.raises(ReconciliationError) as exc_info:
            reconciler.reconcile_gameweek(14)
        assert exc_info.value.computed == 58
        assert exc_info.value.official == 99

    def test_bench_points_not_counted(self, reconciler, db):
        self.build_squad(db)
        # Bench players have 5 points each = 20 total, but must not count
        result = reconciler.reconcile_gameweek(14)
        assert result.details["bench_points"] == 20
        assert result.computed_points == 58  # Starters only (captain 12*2)

    def test_captain_multiplier_applied(self, reconciler, db):
        self.build_squad(db)
        result = reconciler.reconcile_gameweek(14)
        # Player 110 has 12 points x 2 = 24
        captain_row = next(
            s for s in result.details["starters"] if s["player_id"] == 110
        )
        assert captain_row["raw_points"] == 12
        assert captain_row["multiplier"] == 2
        assert captain_row["counted_points"] == 24

    def test_missing_player_gw_stats_scores_zero(self, reconciler, db):
        self.build_squad(db)
        # Delete player 104's GW stats (simulates not playing / missing data)
        # Player 104 had 0 points, so computed should still be 58
        db.execute("DELETE FROM player_gw WHERE player_id = 104 AND gameweek = 14")
        result = reconciler.reconcile_gameweek(14)
        assert result.computed_points == 58

    def test_no_picks_raises(self, reconciler, db):
        # If no my_gw, raises "No official data" first
        with pytest.raises(ReconciliationError, match="No official data"):
            reconciler.reconcile_gameweek(14)

    def test_no_official_data_raises(self, reconciler, db):
        self.build_squad(db)
        db.execute("DELETE FROM my_gw WHERE gameweek = 14")
        with pytest.raises(ReconciliationError, match="No official data"):
            reconciler.reconcile_gameweek(14)