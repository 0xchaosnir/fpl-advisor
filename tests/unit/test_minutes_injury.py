"""Unit tests for minutes model injury reset logic."""
import pytest

from fpl_advisor.domain.minutes import MinutesModel


class TestCheckInjuryResetWithChance:
    """When chance_of_playing is provided, it should be trusted."""

    def test_injury_news_with_chance_does_not_reset(self):
        """Injury news with numeric chance - should NOT reset to 0.1/0.0."""
        model = MinutesModel.__new__(MinutesModel)
        model.db = None  # Not needed for this test

        player = {"news": "Muscular injury - 50% chance of playing",
                  "chance_of_playing_next_round": 50}
        recent_stats = [{"minutes": 90} for _ in range(4)]

        p_start, exp_mins = model._check_injury_reset(player, 0.85, 90.0, recent_stats)

        # Should NOT reset when chance is provided
        assert p_start == 0.85, f"Expected p_start=0.85, got {p_start}"
        assert exp_mins == 90.0, f"Expected exp_mins=90.0, got {exp_mins}"

    def test_doubtful_status_with_chance(self):
        """Doubtful status with numeric chance - should NOT zero out exp_mins."""
        model = MinutesModel.__new__(MinutesModel)
        model.db = None

        player = {"news": "Fitness concern",
                  "chance_of_playing_next_round": 30,
                  "status": "d"}
        recent_stats = [{"minutes": 90} for _ in range(4)]

        p_start, exp_mins = model._check_injury_reset(player, 0.7, 75.0, recent_stats)

        # Should NOT reset when chance is provided
        assert p_start == 0.7, f"Expected p_start=0.7, got {p_start}"
        assert exp_mins == 75.0, f"Expected exp_mins=75.0, got {exp_mins}"


class TestCheckInjuryResetSevereNullChance:
    """Severe injury with no numeric chance - should hard-reset."""

    def test_ruled_out_no_chance_resets(self):
        """Ruled out with no chance - should reset to 0.1/0.0."""
        model = MinutesModel.__new__(MinutesModel)
        model.db = None

        player = {"news": "Ruled out with injury",
                  "chance_of_playing_next_round": None}
        recent_stats = [{"minutes": 90} for _ in range(4)]

        p_start, exp_mins = model._check_injury_reset(player, 0.85, 90.0, recent_stats)

        assert p_start == 0.1, f"Expected p_start=0.1, got {p_start}"
        assert exp_mins == 0.0, f"Expected exp_mins=0.0, got {exp_mins}"

    def test_out_for_no_chance_resets(self):
        """Out for season with no chance - should reset to 0.1/0.0."""
        model = MinutesModel.__new__(MinutesModel)
        model.db = None

        player = {"news": "Out for 6 weeks",
                  "chance_of_playing_next_round": None}
        recent_stats = [{"minutes": 90} for _ in range(4)]

        p_start, exp_mins = model._check_injury_reset(player, 0.85, 90.0, recent_stats)

        assert p_start == 0.1, f"Expected p_start=0.1, got {p_start}"
        assert exp_mins == 0.0, f"Expected exp_mins=0.0, got {exp_mins}"


class TestCheckInjuryResetSoftNullChance:
    """Soft injury with no numeric chance - should moderate, not zero."""

    def test_injury_keyword_moderates(self):
        """Injury keyword with no chance - moderate reduction, not zero."""
        model = MinutesModel.__new__(MinutesModel)
        model.db = None

        player = {"news": "Minor injury",
                  "chance_of_playing_next_round": None}
        recent_stats = [{"minutes": 90} for _ in range(4)]

        p_start, exp_mins = model._check_injury_reset(player, 0.85, 90.0, recent_stats)

        # p_start should be multiplied by 0.5
        assert p_start == 0.425, f"Expected p_start=0.425 (0.85*0.5), got {p_start}"
        assert exp_mins == 90.0, f"Expected exp_mins=90.0, got {exp_mins}"

    def test_doubtful_keyword_moderates(self):
        """Doubtful keyword with no chance - moderate reduction."""
        model = MinutesModel.__new__(MinutesModel)
        model.db = None

        player = {"news": "Doubtful for next match",
                  "chance_of_playing_next_round": None}
        recent_stats = [{"minutes": 90} for _ in range(4)]

        p_start, exp_mins = model._check_injury_reset(player, 0.85, 75.0, recent_stats)

        assert p_start == 0.425, f"Expected p_start=0.425 (0.85*0.5), got {p_start}"
        assert exp_mins == 75.0, f"Expected exp_mins=75.0, got {exp_mins}"

    def test_no_injury_news_no_reset(self):
        """No injury news - should not reset."""
        model = MinutesModel.__new__(MinutesModel)
        model.db = None

        player = {"news": "",
                  "chance_of_playing_next_round": None}
        recent_stats = [{"minutes": 90} for _ in range(4)]

        p_start, exp_mins = model._check_injury_reset(player, 0.85, 90.0, recent_stats)

        assert p_start == 0.85, f"Expected p_start=0.85, got {p_start}"
        assert exp_mins == 90.0, f"Expected exp_mins=90.0, got {exp_mins}"