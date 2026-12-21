"""Leakage tests - predictions must be invariant to future data changes.

These tests build their own temp SQLite DBs using the project's schema and
never access the real data/fpl.db or any file under data/.
"""
import pytest
import sqlite3
import numpy as np
from pathlib import Path

# Import from project source
from fpl_advisor.domain.xpts import XptsEngine, SeasonAvgXptsEngine, NaiveBaseline
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.rules import get_rules_engine, set_rules_engine, RulesEngine
from fpl_advisor.data.db import Database, Budget


# =============================================================================
# SCHEMA - copied from db.py to initialize temp databases
# =============================================================================
SCHEMA = """
-- Teams table
CREATE TABLE IF NOT EXISTS teams (
    team_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    short_name TEXT NOT NULL,
    strength_overall_home INTEGER,
    strength_overall_away INTEGER,
    strength_attack_home INTEGER,
    strength_attack_away INTEGER,
    strength_defence_home INTEGER,
    strength_defence_away INTEGER,
    pulse_id INTEGER,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Players table
CREATE TABLE IF NOT EXISTS players (
    player_id INTEGER PRIMARY KEY,
    first_name TEXT NOT NULL,
    second_name TEXT NOT NULL,
    web_name TEXT NOT NULL,
    team_id INTEGER NOT NULL,
    element_type INTEGER NOT NULL,
    now_cost INTEGER NOT NULL,
    selected_by_percent REAL,
    form REAL,
    points_per_game REAL,
    ep_next REAL,
    ep_this REAL,
    event_points INTEGER,
    status TEXT,
    chance_of_playing_next_round INTEGER,
    chance_of_playing_this_round INTEGER,
    news TEXT,
    news_added TIMESTAMP,
    photo TEXT,
    dreamteam_count INTEGER,
    in_dreamteam BOOLEAN,
    removed BOOLEAN,
    special BOOLEAN,
    total_points INTEGER,
    goals_scored INTEGER,
    assists INTEGER,
    clean_sheets INTEGER,
    goals_conceded INTEGER,
    own_goals INTEGER,
    penalties_saved INTEGER,
    penalties_missed INTEGER,
    yellow_cards INTEGER,
    red_cards INTEGER,
    saves INTEGER,
    bonus INTEGER,
    bps INTEGER,
    influence REAL,
    creativity REAL,
    threat REAL,
    ict_index REAL,
    starts INTEGER,
    expected_goals REAL,
    expected_assists REAL,
    expected_goal_involvements REAL,
    expected_goals_conceded REAL,
    clearances_blocks_interceptions INTEGER,
    recoveries INTEGER,
    tackles INTEGER,
    defensive_contribution INTEGER,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Fixtures table
CREATE TABLE IF NOT EXISTS fixtures (
    fixture_id INTEGER PRIMARY KEY,
    code INTEGER,
    gameweek INTEGER NOT NULL,
    kickoff_utc TIMESTAMP NOT NULL,
    home_team_id INTEGER NOT NULL,
    away_team_id INTEGER NOT NULL,
    finished BOOLEAN NOT NULL DEFAULT 0,
    home_goals INTEGER,
    away_goals INTEGER,
    minutes INTEGER,
    provisional_start_time BOOLEAN,
    team_h_difficulty INTEGER,
    team_a_difficulty INTEGER,
    fetched_at TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Player gameweek stats
CREATE TABLE IF NOT EXISTS player_gw (
    player_id INTEGER NOT NULL,
    gameweek INTEGER NOT NULL,
    fixture_id INTEGER,
    minutes INTEGER,
    started BOOLEAN,
    points INTEGER,
    goals INTEGER,
    assists INTEGER,
    clean_sheets INTEGER,
    saves INTEGER,
    bonus INTEGER,
    bps INTEGER,
    xg REAL,
    xa REAL,
    defensive_contribution INTEGER,
    goals_conceded INTEGER,
    own_goals INTEGER,
    penalties_saved INTEGER,
    penalties_missed INTEGER,
    yellow_cards INTEGER,
    red_cards INTEGER,
    expected_goals REAL,
    expected_assists REAL,
    expected_goal_involvements REAL,
    expected_goals_conceded REAL,
    fetched_at TIMESTAMP,
    PRIMARY KEY (player_id, gameweek)
);

-- My picks per gameweek
CREATE TABLE IF NOT EXISTS my_picks (
    gameweek INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    player_id INTEGER NOT NULL,
    multiplier INTEGER NOT NULL,
    is_captain BOOLEAN NOT NULL DEFAULT 0,
    is_vice_captain BOOLEAN NOT NULL DEFAULT 0,
    PRIMARY KEY (gameweek, slot)
);

-- My gameweek summary
CREATE TABLE IF NOT EXISTS my_gw (
    gameweek INTEGER PRIMARY KEY,
    points INTEGER,
    transfers_cost INTEGER,
    chip TEXT,
    bank INTEGER,
    value INTEGER,
    rank INTEGER,
    overall_rank INTEGER,
    total_points INTEGER,
    event_transfers INTEGER,
    points_on_bench INTEGER,
    fetched_at TIMESTAMP
);
"""


@pytest.fixture
def temp_db(tmp_path):
    """Create a temp SQLite DB initialized with the project schema."""
    db_path = tmp_path / "test_fpl.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()

    db = Database(db_path)
    yield db


@pytest.fixture
def seeded_db(temp_db):
    """Database seeded with test data for leakage tests."""
    db = temp_db

    # Teams (12 columns)
    db.execute("""INSERT INTO teams VALUES (1, 'Liverpool', 'LIV', 100, 102, 85, 87, 45, 47, 1, NULL)""")
    db.execute("""INSERT INTO teams VALUES (2, 'Arsenal', 'ARS', 105, 103, 90, 88, 48, 46, 2, NULL)""")

    # Player 100: Messi-style midfielder, 300 total points, regular starter
    # 50 columns: player_id, first_name, second_name, web_name, team_id, element_type,
    # now_cost, selected_by_percent, form, points_per_game, ep_next, ep_this, event_points,
    # status, chance_of_playing_next_round, chance_of_playing_this_round, news, news_added,
    # photo, dreamteam_count, in_dreamteam, removed, special, total_points, goals_scored,
    # assists, clean_sheets, goals_conceded, own_goals, penalties_saved, penalties_missed,
    # yellow_cards, red_cards, saves, bonus, bps, influence, creativity, threat, ict_index,
    # starts, expected_goals, expected_assists, expected_goal_involvements,
    # expected_goals_conceded, clearances_blocks_interceptions, recoveries, tackles,
    # defensive_contribution, updated_at
    # Player 100: Messi-style midfielder, 300 total points, regular starter
    # Set status='injured' with chance_of_playing_next_round = NULL
    # This tests that in live mode, status reduces p_start, but in backtest_mode it's ignored
    player_vals = [
        100, 'Lionel', 'Messi', 'Messi', 1, 3, 100,     # cols 1-7
        15.0, 2.67, 8.5, 7.0, 0, 0, 'injured', None, None, '', # cols 8-17 (status='injured', chance=NULL)
        None, '', 0, 0, 0, 0, 0, 300, 15, 12,             # cols 18-27 (10 columns)
        3, 2, 0, 0, 0, 0, 0, 0, 0, 0.8,                   # cols 28-37 (10 columns)
        0.5, 0.3, 0, 0, 0, 0, 0, 0, 0, 0,                 # cols 38-47 (10 columns)
        0, 0, None                                            # cols 48-50 (3 columns)
    ]

    placeholders = ','.join(['?'] * len(player_vals))
    db.execute(f"INSERT INTO players VALUES ({placeholders})", player_vals)

    # Fixtures for GW1-5: Team 1 vs Team 2 (home)
    fixtures = [
        (1, 1, "2025-08-16T11:30:00Z", 1, 2, 1),
        (2, 2, "2025-08-23T11:30:00Z", 1, 2, 1),
        (3, 3, "2025-08-30T11:30:00Z", 1, 2, 1),
        (4, 4, "2025-09-13T11:30:00Z", 1, 2, 1),
        (5, 5, "2025-09-20T11:30:00Z", 1, 2, 1),
    ]
    for f in fixtures:
        db.execute("""INSERT INTO fixtures (fixture_id, gameweek, kickoff_utc, home_team_id, away_team_id, finished) VALUES (?, ?, ?, ?, ?, ?)""", list(f))

    # Player GW stats - create history for player 100
    # player_gw has 26 columns: player_id, gameweek, fixture_id, minutes, started, points,
    # goals, assists, clean_sheets, saves, bonus, bps, xg, xa, defensive_contribution,
    # goals_conceded, own_goals, penalties_saved, penalties_missed, yellow_cards, red_cards,
    # expected_goals, expected_assists, expected_goal_involvements, expected_goals_conceded,
    # fetched_at
    # GW1-5: 60 mins, 2 points each (no bonuses, no goals)
    for gw in range(1, 6):
        db.execute("""INSERT INTO player_gw VALUES (100, ?, 1, 60, 1, 2, 0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, NULL)""", (gw,))

    # GW6-9: varying points (4,3,5,2 = 14 pts from 4 GWs), with assists
    gw6_9_points = [4, 3, 5, 2]
    for i, gw in enumerate(range(6, 10)):
        db.execute("""INSERT INTO player_gw VALUES (100, ?, 1, 60, 1, ?, 0, ?, 3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, NULL)""",
                   (gw, gw6_9_points[i], i+1))

    # Keep player with status='i' and NO chance_of_playing_next_round set
    # This tests that in live mode, status is used to reduce p_start,
    # but in backtest mode, status is ignored and p_start stays high based on history.
    # (Already set in player_vals: status='a' was changed to 'i', chance=NULL)

    yield db


def test_naive_baseline_season_avg_no_leakage(seeded_db):
    """NaiveBaseline('season_avg') prediction must not leak from current-state fields.

    Predict GW10, then modify player's current-state fields and future GW rows.
    The GW10 prediction must remain unchanged.
    """
    engine = NaiveBaseline(seeded_db, 'season_avg')

    # Predict GW10 for player 100 (should use avg of GW1-9 where minutes > 0)
    # GW1-5: 2 pts each = 10 pts from 5 GWs
    # GW6-9: 4,3,5,2 = 14 pts from 4 GWs
    # Total: 24 pts from 9 GWs = 2.67 avg
    pred_before = engine.predict(100, 10)

    # Modify current-state fields that should NOT affect season_avg in backtest
    seeded_db.execute("UPDATE players SET points_per_game = 9.9, status = 'i', chance_of_playing_next_round = 50, news = 'injured' WHERE player_id = 100")

    # Insert rows for GW10, GW11, GW12 (future gameweeks)
    for gw in [10, 11, 12]:
        seeded_db.execute("""INSERT OR REPLACE INTO player_gw VALUES (100, ?, 1, 60, 1, 3, 1, 0, 1, 3, 0, 0, 0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL)""", (gw,))

    pred_after = engine.predict(100, 10)

    # The prediction must be identical - backtest_mode should prevent leakage
    assert pred_before == pred_after, f"NaiveBaseline leaked: pred_before={pred_before}, pred_after={pred_after}"


def test_xpts_engine_backtest_mode_no_leakage(seeded_db):
    """XptsEngine with backtest_mode=True must not leak from current-state fields.

    Test that changing status/chance of playing in the players table does NOT affect
    predictions when backtest_mode=True (they should only use historical player_gw data).
    """
    fixtures_model = FixturesModel(seeded_db)
    minutes_model = MinutesModel(seeded_db)
    xpts_engine = XptsEngine(seeded_db, fixtures_model, minutes_model, backtest_mode=True)

    # Predict GW10 for player 100 - this uses historical data only
    pred_before = xpts_engine.predict_player_gw(100, 10)

    # Modify current-state fields that should NOT affect backtest_mode
    seeded_db.execute("UPDATE players SET status = 'a', chance_of_playing_next_round = 100, chance_of_playing_this_round = 100, news = '', points_per_game = 9.9 WHERE player_id = 100")

    pred_after = xpts_engine.predict_player_gw(100, 10)

    # The mean prediction must not change in backtest mode
    assert pred_before.mean == pred_after.mean, f"XptsEngine leaked: pred_before={pred_before.mean}, pred_after={pred_after.mean}"


def test_minutes_model_backtest_mode_no_leakage(seeded_db):
    """MinutesModel with backtest_mode=True must not leak from current-state fields."""
    minutes_model = MinutesModel(seeded_db)

    # Predict minutes for GW10
    pred_before = minutes_model.predict(100, 10, backtest_mode=True)

    # Modify current-state fields that affect minutes prediction in live mode
    seeded_db.execute("UPDATE players SET status = 'i', chance_of_playing_next_round = 50, news = 'injured' WHERE player_id = 100")

    pred_after = minutes_model.predict(100, 10, backtest_mode=True)

    # The prediction must be identical in backtest mode
    assert pred_before.p_start == pred_after.p_start, f"MinutesModel leaked: pred_before.p_start={pred_before.p_start}, pred_after.p_start={pred_after.p_start}"
    assert pred_before.expected_minutes == pred_after.expected_minutes


def test_minutes_model_live_mode_reacts_to_status(seeded_db):
    """MinutesModel in LIVE mode (backtest_mode=False) MUST change when status changes.

    This proves backtest_mode is actually doing something.
    Seeded data has status='injured', so we change to 'available' to show increase.
    """
    minutes_model = MinutesModel(seeded_db)

    # Predict minutes for GW10 in live mode - player starts with status='injured'
    pred_before = minutes_model.predict(100, 10, backtest_mode=False)

    # Change status to available - should increase predicted minutes
    seeded_db.execute("UPDATE players SET status = 'available' WHERE player_id = 100")

    pred_after = minutes_model.predict(100, 10, backtest_mode=False)

    # In live mode, the prediction MUST change
    assert pred_before.p_start != pred_after.p_start, "MinutesModel live mode should react to status change"
    assert pred_after.p_start > pred_before.p_start, "Available status should increase p_start"


def test_naive_baseline_season_avg_hand_computed(seeded_db):
    """NaiveBaseline('season_avg') must match hand-computed PPG from player_gw rows.

    For GW10, use rows with gameweek < 10 AND minutes > 0.
    """
    engine = NaiveBaseline(seeded_db, 'season_avg')

    # Hand-compute PPG for player 100 at GW10
    # Should use GW1-9 where minutes > 0
    rows = seeded_db.fetchall("SELECT points FROM player_gw WHERE player_id = ? AND gameweek < 10 AND minutes > 0", (100,))
    points_list = [r["points"] for r in rows]
    expected_ppg = sum(points_list) / len(points_list) if points_list else 0.0

    # Engine prediction
    actual_pred = engine.predict(100, 10)

    assert abs(expected_ppg - actual_pred) < 0.001, f"PPG mismatch: expected={expected_ppg}, actual={actual_pred}"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])