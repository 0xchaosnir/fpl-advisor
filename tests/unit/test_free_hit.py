"""Unit tests for free_hit module status filtering."""
import pytest
from unittest.mock import MagicMock, patch
from pathlib import Path

from fpl_advisor.data.db import Database
from fpl_advisor.domain.free_hit import FreeHitOptimizer
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.xpts import XptsEngine


class TestFreeHitStatusFiltering:
    """Free Hit optimizer should use status when chance is NULL."""

    def test_free_hit_skips_null_chance_with_unavailable_status(self):
        """NULL chance + injured/suspended status should exclude player."""
        # Create mock database that returns a player with NULL chance and status='injured'
        db = MagicMock()
        db.fetchall.return_value = [
            {'player_id': 1001, 'web_name': 'TestPlayer', 'team_id': 1, 'element_type': 3,
             'now_cost': 50, 'status': 'injured', 'chance_of_playing_next_round': None}
        ]

        fixtures_model = MagicMock()
        minutes_model = MagicMock()
        xpts_engine = MagicMock()

        optimizer = FreeHitOptimizer(db, fixtures_model, minutes_model, xpts_engine)
        optimizer.get_player_minutes = MagicMock(return_value=600)  # >= 300 minutes
        players = optimizer._get_available_players()

        # Player should be excluded due to status='i'
        player_ids = [p['pid'] for p in players]
        assert 1001 not in player_ids, "Player with NULL chance + status='i' should be excluded"

    def test_free_hit_keeps_null_chance_with_available_status(self):
        """NULL chance + available status should include player."""
        db = MagicMock()
        db.fetchall.return_value = [
            {'player_id': 1002, 'web_name': 'HealthyPlayer', 'team_id': 1, 'element_type': 3,
             'now_cost': 50, 'status': 'a', 'chance_of_playing_next_round': None}
        ]

        fixtures_model = MagicMock()
        minutes_model = MagicMock()
        xpts_engine = MagicMock()

        optimizer = FreeHitOptimizer(db, fixtures_model, minutes_model, xpts_engine)
        optimizer.get_player_minutes = MagicMock(return_value=600)
        players = optimizer._get_available_players()

        # Player should be included due to status='a'
        player_ids = [p['pid'] for p in players]
        assert 1002 in player_ids, "Player with NULL chance + status='a' should be included"

    def test_free_hit_skips_suspended_status_with_null_chance(self):
        """NULL chance + suspended status should exclude player."""
        db = MagicMock()
        db.fetchall.return_value = [
            {'player_id': 1003, 'web_name': 'SuspendedPlayer', 'team_id': 1, 'element_type': 3,
             'now_cost': 50, 'status': 'suspended', 'chance_of_playing_next_round': None}
        ]

        fixtures_model = MagicMock()
        minutes_model = MagicMock()
        xpts_engine = MagicMock()

        optimizer = FreeHitOptimizer(db, fixtures_model, minutes_model, xpts_engine)
        optimizer.get_player_minutes = MagicMock(return_value=600)
        players = optimizer._get_available_players()

        # Player should be excluded due to status='s'
        player_ids = [p['pid'] for p in players]
        assert 1003 not in player_ids, "Player with NULL chance + status='s' should be excluded"

    def test_free_hit_keeps_available_status_without_chance(self):
        """NULL chance + NULL status should be treated as available."""
        db = MagicMock()
        db.fetchall.return_value = [
            {'player_id': 1004, 'web_name': 'UnknownPlayer', 'team_id': 1, 'element_type': 3,
             'now_cost': 50, 'status': None, 'chance_of_playing_next_round': None}
        ]

        fixtures_model = MagicMock()
        minutes_model = MagicMock()
        xpts_engine = MagicMock()

        optimizer = FreeHitOptimizer(db, fixtures_model, minutes_model, xpts_engine)
        optimizer.get_player_minutes = MagicMock(return_value=600)
        players = optimizer._get_available_players()

        # Player should be included (NULL status treated as 'available')
        player_ids = [p['pid'] for p in players]
        assert 1004 in player_ids, "Player with NULL chance + NULL status should be included"

    def test_free_hit_skips_low_chance_players(self):
        """Players with chance < 75 should be excluded even if status is available."""
        db = MagicMock()
        db.fetchall.return_value = [
            {'player_id': 1005, 'web_name': 'LowChancePlayer', 'team_id': 1, 'element_type': 3,
             'now_cost': 50, 'status': 'a', 'chance_of_playing_next_round': 50}
        ]

        fixtures_model = MagicMock()
        minutes_model = MagicMock()
        xpts_engine = MagicMock()

        optimizer = FreeHitOptimizer(db, fixtures_model, minutes_model, xpts_engine)
        optimizer.get_player_minutes = MagicMock(return_value=600)
        players = optimizer._get_available_players()

        # Player should be excluded due to chance < 75
        player_ids = [p['pid'] for p in players]
        assert 1005 not in player_ids, "Player with chance=50 should be excluded"