"""Tests for engine decision selection."""
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fpl_advisor.data.db import Database, EngineDecision, EngineDecisionRepo
from fpl_advisor.services.advise import AdviceService
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.xpts import XptsEngine, SeasonAvgXptsEngine, NaiveBaseline


class TestEngineDecisionReadsTable:
    """Engine decision reads table and selects winner by MAE."""

    def test_xpts_wins_with_lower_mae(self, tmp_path):
        """xpts chosen when its MAE is lower than season_avg."""
        # Setup
        db_path = tmp_path / "test.db"
        db = Database(db_path)
        repo = EngineDecisionRepo(db)

        # Seed with xpts having lower MAE
        repo.upsert_engine("xpts", mae=2.0, rmse=2.8, spearman=0.45,
                          n_gw_tested=14, git_sha="abc123")
        repo.upsert_engine("season_avg", mae=2.1, rmse=2.9, spearman=0.50,
                          n_gw_tested=14, git_sha="abc123")

        # Verify best
        best = repo.get_best_engine()
        assert best is not None
        assert best.engine_name == "xpts"
        assert best.mae == 2.0

    def test_season_avg_wins_with_lower_mae(self, tmp_path):
        """season_avg chosen when its MAE is lower than xpts."""
        db = Database(tmp_path / "test.db")
        repo = EngineDecisionRepo(db)

        # Seed with season_avg having lower MAE
        repo.upsert_engine("xpts", mae=2.3, rmse=3.3, spearman=0.22,
                          n_gw_tested=14, git_sha="abc123")
        repo.upsert_engine("season_avg", mae=1.9, rmse=2.7, spearman=0.47,
                          n_gw_tested=14, git_sha="abc123")

        best = repo.get_best_engine()
        assert best is not None
        assert best.engine_name == "season_avg"
        assert best.mae == 1.9


class TestEngineDecisionEmptyTable:
    """Empty table defaults to XptsEngine with warning."""

    def test_empty_table_uses_xpts_engine(self, tmp_path):
        """Empty cache defaults to XptsEngine, not SeasonAvg."""
        db = Database(tmp_path / "test.db")
        repo = EngineDecisionRepo(db)

        # Table is empty
        assert repo.get_best_engine() is None

        # AdviceService should use XptsEngine when empty
        fixtures_model = FixturesModel(db)
        minutes_model = MinutesModel(db)
        xpts_engine = XptsEngine(db, fixtures_model, minutes_model)

        service = AdviceService(db, fixtures_model, minutes_model, xpts_engine)
        assert service.xpts.__class__.__name__ == "XptsEngine"
        assert service.fallback_used is False
        assert "no cache" in service.get_engine_info().lower()


class TestRefreshEngineIdempotent:
    """Running refresh multiple times doesn't duplicate rows."""

    def test_clear_all_is_idempotent(self, tmp_path):
        """clear_all only keeps one row per engine."""
        db = Database(tmp_path / "test.db")
        repo = EngineDecisionRepo(db)

        # Seed with xpts twice (simulating re-run)
        repo.upsert_engine("xpts", mae=2.0, rmse=2.8, spearman=0.45,
                          n_gw_tested=14, git_sha="run1")
        repo.upsert_engine("xpts", mae=2.1, rmse=2.9, spearman=0.46,
                          n_gw_tested=15, git_sha="run2")

        # Get all rows - should be only 1
        rows = db.fetchall("SELECT COUNT(*) as cnt FROM engine_decision")
        assert rows[0]["cnt"] == 1

        # Check the row has the latest values
        latest = db.fetchone("SELECT * FROM engine_decision")
        assert latest["mae"] == 2.1  # Updated value


class TestRefreshEngineEmptyRange:
    """Empty or invalid GW range fails gracefully."""

    def test_gw_start_zero_exits_gracefully(self):
        """--gw-start 0 exits with error message, not crash."""
        from scripts.refresh_engine import run_refresh

        with pytest.raises(SystemExit) as exc_info:
            run_refresh(0, 0, ["xpts"], Path.cwd())

        assert exc_info.value.code == 1

    def test_gw_start_greater_than_gw_end_exits(self):
        """gw_start > gw_end exits with error."""
        from scripts.refresh_engine import run_refresh

        with pytest.raises(SystemExit) as exc_info:
            run_refresh(20, 10, ["xpts"], Path.cwd())

        assert exc_info.value.code == 1


class TestEngineDecisionRepo:
    """Repository operations for engine_decision table."""

    def test_upsert_inserts_new_row(self, tmp_path):
        """upsert_engine inserts new row."""
        db = Database(tmp_path / "test.db")
        repo = EngineDecisionRepo(db)

        repo.upsert_engine("xpts", mae=2.0, rmse=2.8, spearman=0.45,
                          n_gw_tested=14, git_sha="abc123")

        rows = db.fetchall("SELECT * FROM engine_decision WHERE engine_name = 'xpts'")
        assert len(rows) == 1
        assert rows[0]["mae"] == 2.0

    def test_engine_decision_dataclass(self):
        """EngineDecision dataclass holds all fields."""
        decision = EngineDecision(
            engine_name="xpts",
            mae=2.0,
            rmse=2.8,
            spearman=0.45,
            n_gw_tested=14,
            computed_at="2024-01-01 12:00:00",
            git_sha="abc123"
        )

        assert decision.engine_name == "xpts"
        assert decision.mae == 2.0
        assert decision.rmse == 2.8
        assert decision.spearman == 0.45
        assert decision.n_gw_tested == 14
        assert decision.computed_at == "2024-01-01 12:00:00"
        assert decision.git_sha == "abc123"


class TestSelectEngineReturnsNaiveBaseline:
    """Engine selection can return NaiveBaseline when it wins."""

    def test_select_engine_returns_naive_baseline_when_it_wins(self, tmp_path):
        """season_avg_naive winner should return NaiveBaseline instance."""
        db = Database(tmp_path / "test.db")
        repo = EngineDecisionRepo(db)

        # Seed with season_avg_naive having lower MAE
        repo.upsert_engine("xpts", mae=2.5, rmse=3.5, spearman=0.20,
                          n_gw_tested=14, git_sha="abc123")
        repo.upsert_engine("season_avg_naive", mae=1.9, rmse=2.7, spearman=0.47,
                          n_gw_tested=14, git_sha="abc123")

        # Create advice service - it should read from engine_decision
        fixtures_model = FixturesModel(db)
        minutes_model = MinutesModel(db)
        xpts_engine = XptsEngine(db, fixtures_model, minutes_model)

        service = AdviceService(db, fixtures_model, minutes_model, xpts_engine)

        # Verify it uses NaiveBaseline
        assert isinstance(service.xpts, NaiveBaseline)
        assert service.xpts.method == "season_avg"
        assert "season_avg_naive" in service.get_engine_info()
        assert "mae=1.900" in service.get_engine_info()