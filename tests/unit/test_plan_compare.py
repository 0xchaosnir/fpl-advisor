"""Regression tests for `plan compare`, using a temporary database."""
import json
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from fpl_advisor.cli import app as cli
from fpl_advisor.data.db import Database
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.xpts import XptsEngine
from fpl_advisor.services.advise import AdviceService


@pytest.fixture
def db(tmp_path):
    # Database() creates the full schema, so no hand-written tables are needed.
    database = Database(tmp_path / "compare.db")
    # With no match history, strength 10 gives neutral ratings. Low values trip the
    # clean-sheet assert in domain/fixtures.py.
    for team_id, name, short in [(1, "Alpha", "ALP"), (2, "Beta", "BET")]:
        database.execute(
            "INSERT INTO teams (team_id, name, short_name, strength_overall_home,"
            " strength_overall_away, strength_attack_home, strength_attack_away,"
            " strength_defence_home, strength_defence_away, fetched_at)"
            " VALUES (?, ?, ?, 10, 10, 10, 10, 10, 10, 'now')",
            (team_id, name, short),
        )
    for player_id, first, second, team_id in [(11, "Erling", "Haaland", 1), (12, "Test", "Striker", 2)]:
        database.execute(
            "INSERT INTO players (player_id, first_name, second_name, web_name, team_id,"
            " element_type, now_cost, status, points_per_game, fetched_at)"
            " VALUES (?, ?, ?, ?, ?, 4, 80, 'available', 5.0, 'now')",
            (player_id, first, second, second, team_id),
        )
    for gw in range(17, 22):
        database.execute(
            "INSERT INTO fixtures (fixture_id, code, gameweek, home_team_id, away_team_id,"
            " kickoff_utc, finished, fetched_at) VALUES (?, ?, ?, 1, 2, '2027-01-01T12:00:00Z', 0, 'now')",
            (gw, gw, gw),
        )
    return database


def make_service(database):
    fixtures = FixturesModel(database)
    minutes = MinutesModel(database)
    return AdviceService(database, fixtures, minutes, XptsEngine(database, fixtures, minutes))


def test_compare_players_fills_both_xpts_fields(db):
    service = make_service(db)
    result = service.compare_players(11, 12, 17)

    assert result.out_player.name == "Erling Haaland"
    assert result.in_player.name == "Test Striker"
    for candidate, player_id in [(result.out_player, 11), (result.in_player, 12)]:
        means = [service.xpts.predict_player_gw(player_id, gw).mean for gw in range(17, 22)]
        assert candidate.xpts_next_gw == pytest.approx(means[0])
        assert candidate.xpts_5gw == pytest.approx(sum(means))


@pytest.mark.parametrize("output_format", ["json", "plain"])
def test_compare_cli_output(db, monkeypatch, output_format):
    ctx = MagicMock()
    ctx.db = db
    ctx.settings.model_version = "test"
    ctx.rules.season = "2026-27"
    health = MagicMock()
    health.return_value.check_staleness.return_value = {"gate_status": "ok", "gate_message": ""}

    # Only the setup before the compare step is replaced.
    monkeypatch.setattr(cli, "get_context", lambda: ctx)
    monkeypatch.setattr(cli, "HealthService", health)
    monkeypatch.setattr(cli, "assert_gw_complete", lambda *args: None)
    monkeypatch.setattr(cli, "SquadLoader", MagicMock())
    monkeypatch.setattr(cli, "apply_transfers", lambda squad, *args: (squad, []))
    monkeypatch.setattr(cli, "enrich_squad_players", lambda *args, **kwargs: None)

    result = CliRunner().invoke(
        cli.app,
        ["plan", "compare", "--gw", "17", "--out", "11", "--in", "12", "--format", output_format],
    )

    assert result.exit_code == 0, repr(result.exception)
    assert "Haaland" in result.output
    assert "Striker" in result.output