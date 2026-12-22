"""Tests for XptsEngine position averages cache per GW."""
import sqlite3
import tempfile
from pathlib import Path

import pytest
import numpy as np

from fpl_advisor.data.db import Database
from fpl_advisor.domain.xpts import XptsEngine
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel


def create_temp_db_with_fixtures():
    """Create a temp DB with player_gw data for GW1-10 and fixtures."""
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    tmp.close()
    db = Database(Path(tmp.name))

    # Insert teams
    for tid in range(1, 21):
        db.execute("""
            INSERT INTO teams (team_id, name, short_name, strength_overall_home, strength_overall_away,
                               strength_attack_home, strength_attack_away, strength_defence_home, strength_defence_away)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tid, f"Team{tid}", f"T{tid}", 3, 3, 3, 3, 3, 3))

    # Insert players for each position
    player_id = 1
    for etype in [1, 2, 3, 4]:  # GK, DEF, MID, FWD
        for i in range(5):
            db.execute("""
                INSERT INTO players (player_id, first_name, second_name, web_name, team_id, element_type, now_cost, points_per_game)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (player_id, f"First{player_id}", f"Last{player_id}", f"Player{player_id}",
                  (player_id % 20) + 1, etype, 50, 2.0))
            player_id += 1

    # Insert fixtures for GW1-10 (each GW has 10 fixtures)
    fixture_id = 1
    for gw in range(1, 11):
        for i in range(10):
            home_tid = (fixture_id % 20) + 1
            away_tid = ((fixture_id + 1) % 20) + 1
            db.execute("""
                INSERT INTO fixtures (fixture_id, code, gameweek, kickoff_utc, home_team_id, away_team_id, finished, home_goals, away_goals)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (fixture_id, fixture_id * 100, gw, f"2024-01-{gw:02d}T15:00:00Z", home_tid, away_tid, 1, 1, 0))
            fixture_id += 1

    # Insert player_gw data for GW1-10 (finished, varying stats per GW)
    for pid in range(1, player_id):
        for gw in range(1, 11):
            # Vary stats by GW so lookback windows produce different averages
            goals = (pid + gw) % 3
            assists = (pid * 2 + gw) % 2
            points = 4 + goals + assists * 3
            # Vary started/minutes by GW to test caching properly
            started = 1 if (pid + gw) % 4 != 0 else 0  # 75% start rate, varying by GW
            minutes = 90 if started else 0
            if started and (pid + gw) % 5 == 0:
                minutes = 60  # Some starts are < 90 min
            db.execute("""
                INSERT INTO player_gw (player_id, gameweek, fixture_id, minutes, started, points, goals, assists,
                                       clean_sheets, saves, bonus, bps, goals_conceded, yellow_cards, red_cards,
                                       expected_goals, expected_assists, defensive_contribution)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (pid, gw, ((pid + gw) % 100) + 1, minutes, started, points, goals, assists,
                  1 if (pid + gw) % 3 == 0 else 0, 0, 1, 20, 0, 0, 0, 0.2 + (gw % 3) * 0.2, 0.1 + (gw % 2) * 0.1, 15))

    return db


class TestXptsPositionCache:
    """Test that position averages are cached per GW, not globally."""

    def test_position_averages_cached_per_gw(self):
        """Position averages should differ between GW5 and GW10."""
        db = create_temp_db_with_fixtures()
        fixtures_model = FixturesModel(db)
        minutes_model = MinutesModel(db)
        engine = XptsEngine(db, fixtures_model, minutes_model, lookback_gws=6)

        # Call for GW5
        engine._compute_position_averages(5)
        gw5_rates = engine._pos_avg_rates_by_gw.get(5)
        assert gw5_rates is not None, "GW5 rates should be cached"

        # Call for GW10
        engine._compute_position_averages(10)
        gw10_rates = engine._pos_avg_rates_by_gw.get(10)
        assert gw10_rates is not None, "GW10 rates should be cached"

        # Verify both GWs have entries
        assert 5 in engine._pos_avg_rates_by_gw
        assert 10 in engine._pos_avg_rates_by_gw
        assert len(engine._pos_avg_rates_by_gw) == 2, f"Expected 2 GW entries, got {len(engine._pos_avg_rates_by_gw)}"

        # The rates should differ because the lookback windows are different
        # (GW5 uses GW1-4, GW10 uses GW5-9)
        # At least one position's rates should differ
        rates_differ = False
        for etype in [1, 2, 3, 4]:
            r5 = engine._pos_avg_rates_by_gw[5].get(etype, {})
            r10 = engine._pos_avg_rates_by_gw[10].get(etype, {})
            # Check the actual stored keys (goals, assists, cs)
            for key in ["goals", "assists", "cs"]:
                v5 = float(r5.get(key, 0))
                v10 = float(r10.get(key, 0))
                if abs(v5 - v10) > 0.01:
                    rates_differ = True
                    break

        assert rates_differ, "Position averages should differ between GW5 and GW10"

    def test_second_call_same_gw_uses_cache(self):
        """Second call for same GW should not recompute (should keep modified values)."""
        db = create_temp_db_with_fixtures()
        fixtures_model = FixturesModel(db)
        minutes_model = MinutesModel(db)
        engine = XptsEngine(db, fixtures_model, minutes_model, lookback_gws=6)

        # First call
        engine._compute_position_averages(5)
        # Modify the cached value to detect recomputation
        engine._pos_avg_rates_by_gw[5][1]["goals_per_90"] = 999.0

        # Second call should NOT overwrite our modification
        engine._compute_position_averages(5)
        assert engine._pos_avg_rates_by_gw[5][1]["goals_per_90"] == 999.0, \
            "Second call should use cached value, not recompute"


class TestMinutesPositionCache:
    """Test that minutes position averages are cached per GW, not globally."""

    def test_position_averages_cached_per_gw(self):
        """Position averages for starts/mins should differ between GW5 and GW10."""
        db = create_temp_db_with_fixtures()
        fixtures_model = FixturesModel(db)
        minutes_model = MinutesModel(db)

        # Call for GW5
        minutes_model._compute_position_averages(5)
        gw5_starts = minutes_model._position_avg_starts_by_gw.get(5)
        gw5_mins = minutes_model._position_avg_mins_by_gw.get(5)
        assert gw5_starts is not None, "GW5 starts should be cached"
        assert gw5_mins is not None, "GW5 mins should be cached"

        # Call for GW10
        minutes_model._compute_position_averages(10)
        gw10_starts = minutes_model._position_avg_starts_by_gw.get(10)
        gw10_mins = minutes_model._position_avg_mins_by_gw.get(10)
        assert gw10_starts is not None, "GW10 starts should be cached"
        assert gw10_mins is not None, "GW10 mins should be cached"

        # Verify both GWs have entries
        assert 5 in minutes_model._position_avg_starts_by_gw
        assert 10 in minutes_model._position_avg_starts_by_gw
        assert 5 in minutes_model._position_avg_mins_by_gw
        assert 10 in minutes_model._position_avg_mins_by_gw
        assert len(minutes_model._position_avg_starts_by_gw) == 2
        assert len(minutes_model._position_avg_mins_by_gw) == 2

        # The values should differ because the lookback windows are different
        # (GW5 uses GW1-4, GW10 uses GW5-9)
        # Check that at least one position's starts or mins differ
        diff_found = False
        for etype in [1, 2, 3, 4]:
            s5 = float(minutes_model._position_avg_starts_by_gw[5].get(etype, 0))
            s10 = float(minutes_model._position_avg_starts_by_gw[10].get(etype, 0))
            if abs(s5 - s10) > 0.01:
                diff_found = True
                break
            m5 = float(minutes_model._position_avg_mins_by_gw[5].get(etype, 0))
            m10 = float(minutes_model._position_avg_mins_by_gw[10].get(etype, 0))
            if abs(m5 - m10) > 0.01:
                diff_found = True
                break

        assert diff_found, "Position averages (starts/mins) should differ between GW5 and GW10"

    def test_second_call_same_gw_uses_cache(self):
        """Second call for same GW should not recompute (should keep modified values)."""
        db = create_temp_db_with_fixtures()
        fixtures_model = FixturesModel(db)
        minutes_model = MinutesModel(db)

        # First call
        minutes_model._compute_position_averages(5)
        # Modify the cached value to detect recomputation
        minutes_model._position_avg_starts_by_gw[5][1] = 0.999

        # Second call should NOT overwrite our modification
        minutes_model._compute_position_averages(5)
        assert minutes_model._position_avg_starts_by_gw[5][1] == 0.999, \
            "Second call should use cached value, not recompute"