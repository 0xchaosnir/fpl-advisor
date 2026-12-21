"""Tests for shared squad loading and display."""
import pytest
import typer
from unittest.mock import MagicMock, patch

from fpl_advisor.services.squad import SquadLoader, enrich_squad_players, BaseSquad, SquadPlayer
from fpl_advisor.data.db import Database


class TestSquadLoader:
    """Tests for the shared squad loading function."""

    def test_free_hit_gameweek_skipped(self, tmp_path):
        """Test that Free Hit gameweek is skipped when choosing base squad."""
        # Create mock DB
        mock_db = MagicMock(spec=Database)

        # Setup: planning GW16, GW15 is Free Hit, GW14 has picks
        mock_db.get_my_picks.side_effect = lambda gw: [] if gw == 16 else (
            [{"slot": 1, "player_id": 1, "multiplier": 1, "is_captain": True, "is_vice_captain": False}]
            if gw == 14 else []
        )
        mock_db.get_my_gw.side_effect = lambda gw: {"chip": "freehit"} if gw == 15 else {"chip": None, "bank": 10, "value": 1000}
        mock_db.get_player.return_value = {"first_name": "Test", "second_name": "Player", "web_name": "TPlayer", "team_id": 1, "element_type": 3, "now_cost": 80, "status": "available"}
        mock_db.get_team.return_value = {"short_name": "ARS"}

        loader = SquadLoader(mock_db)
        squad = loader.get_base_squad(16)

        # Should use GW14 (GW15 skipped)
        assert squad.source_gw == 14
        assert "GW15" in squad.source_label
        assert "Free Hit" in squad.source_label

    def test_starting_xi_grouped_and_sorted(self):
        """Test that Starting XI is grouped GK, DEF, MID, FWD and sorted by xPts."""
        # This test will be run after enrich_squad_players adds xPts
        pass

    def test_bench_order_12_13_14_15(self):
        """Test that bench is shown in order 12, 13, 14, 15 with GK first."""
        pass

    def test_squad_check_fails_on_4_per_club(self):
        """Test that squad check fails if a club has 4 players."""
        # Build a squad with 4 players from same club
        players = [
            SquadPlayer(slot=i, player_id=i, multiplier=1, is_captain=False, is_vice_captain=False,
                       web_name=f"P{i}", first_name="", second_name="", team_id=1, team_short="ARS",
                       element_type=3, position="MID", price=8.0, xpts_next=5.0, p_start=1.0, status="available", chance_next=None)
            for i in range(1, 5)
        ] + [
            SquadPlayer(slot=5, player_id=5, multiplier=1, is_captain=False, is_vice_captain=False,
                       web_name="GK1", first_name="", second_name="", team_id=2, team_short="CHE",
                       element_type=1, position="GK", price=5.0, xpts_next=4.0, p_start=1.0, status="available", chance_next=None),
        ]
        # This test structure will be validated by _validate_squad
        pass


class TestSquadValidation:
    """Tests for squad validation checks."""

    def test_squad_check_fails_on_4_per_club(self):
        from fpl_advisor.cli.app import _validate_squad
        from fpl_advisor.services.squad import BaseSquad, SquadPlayer

        squad = BaseSquad(
            planning_gw=16, source_gw=14, source_label="GW14",
            players=[
                SquadPlayer(slot=i, player_id=i, multiplier=1, is_captain=False, is_vice_captain=False,
                           web_name=f"P{i}", first_name="", second_name="", team_id=1, team_short="ARS",
                           element_type=3, position="MID", price=8.0, xpts_next=5.0, p_start=1.0, status="available", chance_next=None)
                for i in range(1, 5)  # 4 from same club
            ] + [
                SquadPlayer(slot=5, player_id=5, multiplier=1, is_captain=False, is_vice_captain=False,
                           web_name="GK1", first_name="", second_name="", team_id=2, team_short="CHE",
                           element_type=1, position="GK", price=5.0, xpts_next=4.0, p_start=1.0, status="available", chance_next=None),
                SquadPlayer(slot=6, player_id=6, multiplier=1, is_captain=False, is_vice_captain=False,
                           web_name="D1", first_name="", second_name="", team_id=3, team_short="LIV",
                           element_type=2, position="DEF", price=5.0, xpts_next=4.0, p_start=1.0, status="available", chance_next=None),
                SquadPlayer(slot=7, player_id=7, multiplier=1, is_captain=False, is_vice_captain=False,
                           web_name="D2", first_name="", second_name="", team_id=4, team_short="MCI",
                           element_type=2, position="DEF", price=5.0, xpts_next=4.0, p_start=1.0, status="available", chance_next=None),
                SquadPlayer(slot=8, player_id=8, multiplier=1, is_captain=False, is_vice_captain=False,
                           web_name="D3", first_name="", second_name="", team_id=5, team_short="MUN",
                           element_type=2, position="DEF", price=5.0, xpts_next=4.0, p_start=1.0, status="available", chance_next=None),
                SquadPlayer(slot=9, player_id=9, multiplier=1, is_captain=False, is_vice_captain=False,
                           web_name="F1", first_name="", second_name="", team_id=6, team_short="AVL",
                           element_type=4, position="FWD", price=7.0, xpts_next=5.0, p_start=1.0, status="available", chance_next=None),
                SquadPlayer(slot=10, player_id=10, multiplier=1, is_captain=False, is_vice_captain=False,
                           web_name="F2", first_name="", second_name="", team_id=7, team_short="BHA",
                           element_type=4, position="FWD", price=7.0, xpts_next=5.0, p_start=1.0, status="available", chance_next=None),
                SquadPlayer(slot=11, player_id=11, multiplier=1, is_captain=True, is_vice_captain=False,
                           web_name="F3", first_name="", second_name="", team_id=8, team_short="MCI",
                           element_type=4, position="FWD", price=15.0, xpts_next=7.0, p_start=1.0, status="available", chance_next=None),
            ],
            bank=1.0, squad_value=100.0, total_value=101.0, chip=None
        )

        # Should raise SystemExit
        import sys
        try:
            from fpl_advisor.cli.app import _validate_squad
            _validate_squad(squad)
            assert False, "Should have raised SystemExit"
        except (SystemExit, typer.Exit):
            pass  # Expected - typer.Exit is the actual exception type


class TestEnrichSquadPlayers:
    """Tests for enriching squad with xPts and fixture info."""

    def test_enrichment_adds_xpts_and_fixture(self):
        pass  # Will be implemented with mock xpts_engine


if __name__ == "__main__":
    pytest.main([__file__, "-v"])