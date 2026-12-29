"""Availability (status and chance of playing) in MinutesModel.predict."""
import pytest

from fpl_advisor.data.db import Database
from fpl_advisor.domain.minutes import MinutesModel

GW = 17


def predict(tmp_path, status="available", chance=None, minutes=(90, 0, 90, 90, 90, 90),
            news="", backtest_mode=False):
    """Predict for one player whose last len(minutes) gameweeks are given."""
    db = Database(tmp_path / f"m{len(list(tmp_path.iterdir()))}.db")
    db.execute(
        "INSERT INTO teams (team_id, name, short_name, strength_overall_home,"
        " strength_overall_away, strength_attack_home, strength_attack_away,"
        " strength_defence_home, strength_defence_away, fetched_at)"
        " VALUES (1, 'Alpha', 'ALP', 3, 3, 3, 3, 3, 3, 'now')"
    )
    db.execute(
        "INSERT INTO players (player_id, first_name, second_name, web_name, team_id,"
        " element_type, now_cost, status, chance_of_playing_next_round, news, fetched_at)"
        " VALUES (1, 'Test', 'Player', 'Player', 1, 4, 80, ?, ?, ?, 'now')",
        (status, chance, news),
    )
    for gw, mins in zip(range(GW - len(minutes), GW), minutes):
        db.execute(
            "INSERT INTO player_gw (player_id, gameweek, minutes, started, points, fetched_at)"
            " VALUES (1, ?, ?, ?, 2, 'now')",
            (gw, mins, mins > 0),
        )
    return MinutesModel(db).predict(1, GW, backtest_mode=backtest_mode)


@pytest.mark.parametrize("chance", [0, 50, 75, 100, None])
@pytest.mark.parametrize("status", ["available", "injured"])
def test_status_and_chance(tmp_path, status, chance):
    base = predict(tmp_path).p_start
    result = predict(tmp_path, status=status, chance=chance)
    factor = 0.0 if status == "injured" else 1.0 if chance is None else chance / 100
    assert 0 < base < 1
    assert result.p_start == pytest.approx(base * factor)
    assert result.expected_minutes_total == pytest.approx(result.p_start * result.expected_minutes)


@pytest.mark.parametrize("status", ["suspended", "unavailable", "not_in_squad"])
def test_other_unavailable_statuses(tmp_path, status):
    assert predict(tmp_path, status=status, chance=100).p_start == 0


@pytest.mark.parametrize("news", ["", "Knock, doubtful"])
@pytest.mark.parametrize("chance, factor", [(75, 0.75), (None, 0.5)])
def test_doubtful(tmp_path, chance, factor, news):
    base = predict(tmp_path).p_start
    result = predict(tmp_path, status="doubtful", chance=chance, news=news)
    assert result.p_start == pytest.approx(base * factor)


@pytest.mark.parametrize("minutes", [(), (90, 90), (90, 90, 90, 0, 0, 0)])
def test_history_edge_cases(tmp_path, minutes):
    base = predict(tmp_path, minutes=minutes).p_start
    assert base > 0
    assert predict(tmp_path, minutes=minutes, chance=0).p_start == 0
    assert predict(tmp_path, minutes=minutes, status="injured").p_start == 0
    assert predict(tmp_path, minutes=minutes, chance=50).p_start == pytest.approx(base * 0.5)


def test_backtest_mode_ignores_availability(tmp_path):
    base = predict(tmp_path, backtest_mode=True).p_start
    out = predict(tmp_path, status="injured", chance=0, news="Ruled out", backtest_mode=True)
    assert out.p_start == pytest.approx(base)
