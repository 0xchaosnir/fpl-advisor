"""Tests for injury filtering in AdviceService (_is_available helper and behavioral tests)."""

import sqlite3
import tempfile
from pathlib import Path
from collections import namedtuple

import pytest

from fpl_advisor.services.advise import AdviceService
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.xpts import NaiveBaseline
from unittest.mock import patch


@pytest.fixture
def mock_db():
    """Create a temporary SQLite database with minimal schema for testing."""
    tmpdir = tempfile.mkdtemp()
    db_path = Path(tmpdir) / "test.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE teams (
            team_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            short_name TEXT NOT NULL
        );
        CREATE TABLE players (
            player_id INTEGER PRIMARY KEY,
            first_name TEXT NOT NULL,
            second_name TEXT NOT NULL,
            web_name TEXT NOT NULL,
            team_id INTEGER NOT NULL,
            element_type INTEGER NOT NULL,
            points_per_game REAL,
            status TEXT,
            chance_of_playing_next_round INTEGER,
            now_cost INTEGER,
            ep_next REAL
        );
        CREATE TABLE fixtures (
            fixture_id INTEGER PRIMARY KEY,
            gameweek INTEGER NOT NULL,
            home_team_id INTEGER NOT NULL,
            away_team_id INTEGER NOT NULL
        );
        CREATE TABLE my_picks (
            gameweek INTEGER NOT NULL,
            slot INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            multiplier INTEGER NOT NULL,
            is_captain BOOLEAN NOT NULL,
            is_vice_captain BOOLEAN NOT NULL,
            PRIMARY KEY (gameweek, slot)
        );
        CREATE TABLE my_gameweek (
            gameweek INTEGER PRIMARY KEY,
            bank INTEGER NOT NULL,
            value INTEGER NOT NULL,
            total INTEGER NOT NULL
        );
        CREATE TABLE engine_decision (
            engine_name TEXT PRIMARY KEY,
            mae REAL NOT NULL,
            rmse REAL NOT NULL,
            spearman REAL NOT NULL,
            n_gw_tested INTEGER NOT NULL,
            computed_at TEXT NOT NULL,
            git_sha TEXT NOT NULL
        );
        CREATE TABLE player_gw (
            player_id INTEGER NOT NULL,
            gameweek INTEGER NOT NULL,
            minutes INTEGER NOT NULL,
            started BOOLEAN NOT NULL,
            points INTEGER NOT NULL,
            PRIMARY KEY (player_id, gameweek)
        );
    """)
    # Teams
    conn.execute("INSERT INTO teams (team_id, name, short_name) VALUES (1, 'Arsenal', 'ARS')")
    conn.execute("INSERT INTO teams (team_id, name, short_name) VALUES (2, 'Chelsea', 'CHE')")
    conn.execute("INSERT INTO teams (team_id, name, short_name) VALUES (3, 'Brighton', 'BHA')")
    conn.execute("INSERT INTO teams (team_id, name, short_name) VALUES (4, 'Man City', 'MCI')")

    # Players for unit tests (tests 1-4): _is_available helper
    # player 1: chance=100 -> available
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (1, 'Player', 'One', 'PlayerOne', 1, 3, 5.5, 'available', 100, 80, 5.5)")
    # player 2: chance=50 -> unavailable
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (2, 'Player', 'Two', 'PlayerTwo', 1, 3, 5.5, 'injured', 50, 80, 0.0)")
    # player 3: chance=NULL, status='injured' -> unavailable
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (3, 'Player', 'Three', 'PlayerThree', 2, 4, 7.0, 'injured', NULL, 90, 0.0)")
    # player 4: chance=NULL, status='available' -> available
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (4, 'Player', 'Four', 'PlayerFour', 2, 4, 7.0, 'available', NULL, 90, 7.0)")

    # Players for behavioral tests (5-6): captain and transfer
    # Injured high-PPG player (João Pedro analog)
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (10, 'Joao', 'Pedro', 'Joao Pedro', 3, 4, 7.8, 'injured', 0, 100, 0.0)")
    # Healthy lower-PPG player
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (11, 'Erling', 'Haaland', 'Haaland', 4, 4, 6.8, 'available', 100, 150, 6.8)")
    # Another healthy midfielder
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (12, 'Martin', 'Odegaard', 'Odegaard', 1, 3, 6.0, 'available', 100, 90, 6.0)")
    # Transfer target: injured high xPts
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (20, 'Bukayo', 'Saka', 'Saka', 1, 3, 5.3, 'injured', 0, 80, 0.0)")
    # Transfer target: healthy
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (21, 'Harvey', 'Barnes', 'Barnes', 3, 3, 5.5, 'available', 100, 64, 5.5)")
    # Current squad player to transfer out (low PPG)
    conn.execute("INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, points_per_game, status, chance_of_playing_next_round, now_cost, ep_next) VALUES (30, 'Cole', 'Palmer', 'Palmer', 2, 3, 4.1, 'available', 100, 95, 4.1)")

    # Fixtures (minimal)
    conn.execute("INSERT INTO fixtures (fixture_id, gameweek, home_team_id, away_team_id) VALUES (1, 16, 1, 2)")
    conn.execute("INSERT INTO fixtures (fixture_id, gameweek, home_team_id, away_team_id) VALUES (2, 16, 3, 4)")

    # Player GW data for minutes model (recent GWs 10-15 for lookback=6)
    # Haaland (pid=11): played 90 min in all recent GWs
    for gw in range(10, 16):
        conn.execute("INSERT INTO player_gw (player_id, gameweek, minutes, started, points) VALUES (11, ?, 90, 1, 1)", (gw,))
    # Odegaard (pid=12): played 90 min in all recent GWs
    for gw in range(10, 16):
        conn.execute("INSERT INTO player_gw (player_id, gameweek, minutes, started, points) VALUES (12, ?, 90, 1, 1)", (gw,))
    # Palmer (pid=30): played 90 min in all recent GWs
    for gw in range(10, 16):
        conn.execute("INSERT INTO player_gw (player_id, gameweek, minutes, started, points) VALUES (30, ?, 90, 1, 1)", (gw,))
    # Barnes (pid=21): played 90 min in all recent GWs
    for gw in range(10, 16):
        conn.execute("INSERT INTO player_gw (player_id, gameweek, minutes, started, points) VALUES (21, ?, 90, 1, 1)", (gw,))
    # Saka (pid=20): injured, 0 min
    for gw in range(10, 16):
        conn.execute("INSERT INTO player_gw (player_id, gameweek, minutes, started, points) VALUES (20, ?, 0, 0, 0)", (gw,))

    # My picks for GW16: squad with Haaland (captain), Odegaard, Palmer
    conn.execute("INSERT INTO my_picks (gameweek, slot, player_id, multiplier, is_captain, is_vice_captain) VALUES (16, 1, 11, 1, 1, 0)")  # Haaland captain
    conn.execute("INSERT INTO my_picks (gameweek, slot, player_id, multiplier, is_captain, is_vice_captain) VALUES (16, 2, 12, 1, 0, 1)")  # Odegaard VC
    conn.execute("INSERT INTO my_picks (gameweek, slot, player_id, multiplier, is_captain, is_vice_captain) VALUES (16, 3, 30, 1, 0, 0)")  # Palmer

    # Budget
    conn.execute("INSERT INTO my_gameweek (gameweek, bank, value, total) VALUES (16, 10, 1000, 1010)")

    # Engine decision (season_avg_naive)
    conn.execute("INSERT INTO engine_decision (engine_name, mae, rmse, spearman, n_gw_tested, computed_at, git_sha) VALUES ('season_avg_naive', 1.9, 2.0, 0.5, 14, '2026-12-15', 'abc123')")

    conn.commit()
    conn.close()

    class MockDB:
        def __init__(self, path):
            self.path = str(path)

        def get_player(self, player_id):
            with sqlite3.connect(self.path) as c:
                c.row_factory = sqlite3.Row
                r = c.execute("SELECT * FROM players WHERE player_id = ?", (player_id,)).fetchone()
                return dict(r) if r else None

        def fetchall(self, sql, params=()):
            with sqlite3.connect(self.path) as c:
                c.row_factory = sqlite3.Row
                return [dict(r) for r in c.execute(sql, params)]

        def fetchone(self, sql, params=()):
            with sqlite3.connect(self.path) as c:
                c.row_factory = sqlite3.Row
                r = c.execute(sql, params).fetchone()
                return dict(r) if r else None

        def execute(self, sql, params=()):
            with sqlite3.connect(self.path) as c:
                return c.execute(sql, params)

        def get_my_picks(self, gameweek):
            with sqlite3.connect(self.path) as c:
                c.row_factory = sqlite3.Row
                return [dict(r) for r in c.execute("SELECT * FROM my_picks WHERE gameweek = ?", (gameweek,))]

        def current_budget(self, entry_id, gameweek):
            with sqlite3.connect(self.path) as c:
                c.row_factory = sqlite3.Row
                r = c.execute("SELECT bank, value, total FROM my_gameweek WHERE gameweek = ?", (gameweek,)).fetchone()
                if r:
                    Budget = namedtuple('Budget', ['bank', 'value', 'total'])
                    return Budget(bank=r['bank']/10.0, value=r['value']/10.0, total=r['total']/10.0)
                return None

        def get_finished_gameweeks(self):
            return []

        def get_player_gw(self, player_id, gameweek):
            with sqlite3.connect(self.path) as c:
                c.row_factory = sqlite3.Row
                r = c.execute("SELECT * FROM player_gw WHERE player_id = ? AND gameweek = ?", (player_id, gameweek)).fetchone()
                return dict(r) if r else None

    yield MockDB(db_path)
    # Cleanup
    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)


class TestIsAvailableHelper:
    """Tests 1-4: _is_available helper in isolation."""

    def test_is_available_chance_100(self, mock_db):
        """Test 1: chance_of_playing_next_round=100 -> True."""
        service = AdviceService(mock_db, FixturesModel(mock_db), MinutesModel(mock_db), NaiveBaseline(mock_db))
        player = mock_db.get_player(1)  # chance=100
        assert service._is_available(player) is True

    def test_is_available_chance_50(self, mock_db):
        """Test 2: chance_of_playing_next_round=50 -> False (< 75)."""
        service = AdviceService(mock_db, FixturesModel(mock_db), MinutesModel(mock_db), NaiveBaseline(mock_db))
        player = mock_db.get_player(2)  # chance=50
        assert service._is_available(player) is False

    def test_is_available_chance_null_when_injured(self, mock_db):
        """Test 3: chance=NULL, status='injured' -> False (injured proxy)."""
        service = AdviceService(mock_db, FixturesModel(mock_db), MinutesModel(mock_db), NaiveBaseline(mock_db))
        player = mock_db.get_player(3)  # chance=NULL, status='injured'
        assert service._is_available(player) is False

    def test_is_available_chance_null_when_available(self, mock_db):
        """Test 4: chance=NULL, status='available' -> True (available proxy)."""
        service = AdviceService(mock_db, FixturesModel(mock_db), MinutesModel(mock_db), NaiveBaseline(mock_db))
        player = mock_db.get_player(4)  # chance=NULL, status='available'
        assert service._is_available(player) is True


class TestBehavioralInjuryFilter:
    """Tests 5-6: Behavioral tests verifying output of get_captain_advice and _find_replacements."""

    def test_captain_excludes_injured_player(self, mock_db):
        """Test 5: Injured high-PPG player (Joao Pedro 7.8) must NOT be captain recommendation.
        Squad has Haaland (6.8, healthy) as captain -> must remain captain.
        Joao Pedro is NOT in squad, but if he were a starter he'd be filtered.
        """
        service = AdviceService(mock_db, FixturesModel(mock_db), MinutesModel(mock_db), NaiveBaseline(mock_db))

        # Call get_captain_advice
        result = service.get_captain_advice(16)

        # Recommended captain must be Haaland (pid=11), not an injured player
        assert result.recommended is not None, "Should have a captain recommendation"
        assert result.recommended.player_id == 11, f"Expected Haaland (pid=11), got {result.recommended.name} (pid={result.recommended.player_id})"

        # Verify no injured player appears in alternatives
        all_options = [result.recommended] + result.alternatives
        for opt in all_options:
            player = mock_db.get_player(opt.player_id)
            # All recommended captains must be available
            assert service._is_available(player), f"Captain alternative {opt.name} is injured/unavailable"


    def test_transfer_in_excludes_injured(self, mock_db):
        """Test 6: Injured high-xPts target (Saka, pid=20) must NOT appear in candidates_in.
        Palmer (pid=30) is the transfer-out candidate (lowest xPts in squad).
        Transfer targets for MID: Saka (injured, 5.3 PPG) and Barnes (healthy, 5.5 PPG).
        Only Barnes should appear in candidates_in.
        """
        service = AdviceService(mock_db, FixturesModel(mock_db), MinutesModel(mock_db), NaiveBaseline(mock_db))

        # Call get_transfer_advice
        result = service.get_transfer_advice(16)

        # Verify Palmer is a candidate out (he's the lowest xPts starter)
        assert len(result.candidates_out) >= 1
        out_names = [c.name for c in result.candidates_out]
        assert "Palmer" in " ".join(out_names), f"Palmer should be a candidate out, got: {out_names}"

        # candidates_in for MID should include Barnes (healthy) but NOT Saka (injured)
        mid_candidates_in = [c for c in result.candidates_in if c.position == "MID"]
        mid_names = [c.name for c in mid_candidates_in]

        # Saka (pid=20) is injured - must NOT appear
        assert "Saka" not in " ".join(mid_names), f"Injured Saka should NOT be in candidates_in, got: {mid_names}"

        # Barnes (pid=21) is healthy - MUST appear
        assert "Barnes" in " ".join(mid_names), f"Healthy Barnes should be in candidates_in, got: {mid_names}"

        # Additional check: all candidates_in must pass _is_available
        for cand in result.candidates_in:
            player = mock_db.get_player(cand.player_id)
            assert service._is_available(player), f"candidates_in contains unavailable player: {cand.name}"


class TestEntryIdPassing:
    """Test that entry_id is properly passed through to current_budget."""

    def test_get_transfer_advice_uses_entry_id(self, mock_db):
        """Test that get_transfer_advice passes the correct entry_id to current_budget."""
        custom_entry_id = 999888
        service = AdviceService(
            mock_db,
            FixturesModel(mock_db),
            MinutesModel(mock_db),
            NaiveBaseline(mock_db),
            entry_id=custom_entry_id
        )

        original_current_budget = mock_db.current_budget
        called_with = {}

        def mock_current_budget(entry_id, gameweek):
            called_with['entry_id'] = entry_id
            called_with['gameweek'] = gameweek
            return original_current_budget(entry_id, gameweek)

        with patch.object(mock_db, 'current_budget', side_effect=mock_current_budget):
            service.get_transfer_advice(16)

        assert called_with['entry_id'] == custom_entry_id, f"Expected entry_id {custom_entry_id}, got {called_with.get('entry_id')}"

    def test_get_transfer_advice_default_entry_id(self, mock_db):
        """Test that default entry_id (2219909) is used when not specified."""
        service = AdviceService(
            mock_db,
            FixturesModel(mock_db),
            MinutesModel(mock_db),
            NaiveBaseline(mock_db)
            # No entry_id specified, should use default 2219909
        )

        called_with = {}

        def mock_current_budget(entry_id, gameweek):
            called_with['entry_id'] = entry_id
            called_with['gameweek'] = gameweek
            Budget = namedtuple('Budget', ['bank', 'value', 'total'])
            return Budget(bank=1.0, value=100.0, total=101.0)

        with patch.object(mock_db, 'current_budget', side_effect=mock_current_budget):
            service.get_transfer_advice(16)

        assert called_with['entry_id'] == 2219909, f"Expected default entry_id 2219909, got {called_with.get('entry_id')}"