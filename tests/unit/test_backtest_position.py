"""Tests for per-position backtest metrics."""
import pytest
import numpy as np
from unittest.mock import MagicMock, patch

from fpl_advisor.domain.backtest import BacktestRunner, BacktestResult, PositionMetrics, POS_NAMES


class TestBacktestPerPosition:
    """Per-position backtest metrics tests."""

    def test_backtest_per_position_sums(self):
        """Hand-seed 4 players (one per position) with known predictions and actuals."""
        # Create mock components
        mock_db = MagicMock()

        # Player positions: 100->GK, 101->DEF, 102->MID, 103->FWD
        player_positions = {100: 1, 101: 2, 102: 3, 103: 4}

        # Create mock xpts engine
        mock_xpts = MagicMock()
        mock_xpts.predict_player_gw = MagicMock(return_value=MagicMock(mean=5.0))

        # Set up mock db.fetchone to provide fixture data
        mock_db.get_player_gw = MagicMock(side_effect=lambda pid, gw: {
            'minutes': 60,
            'points': {100: 4, 101: 6, 102: 8, 103: 7}.get(pid, 4)
        })

        # Predictions: xpts predictions are all 5.0, actuals vary by position
        actuals = {
            1: {100: 4, 101: 6, 102: 8, 103: 7},  # GW1 actuals
            2: {100: 4, 101: 6, 102: 8, 103: 7}    # GW2 actuals
        }

        # Run backtest
        runner = BacktestRunner(mock_db, mock_xpts)
        result = runner._test_xpts(
            list(player_positions.keys()),
            player_positions,
            1, 2,
            actuals
        )

        # Verify per-position metrics exist
        assert len(result.per_position) == 4
        assert 'GK' in result.per_position
        assert 'DEF' in result.per_position
        assert 'MID' in result.per_position
        assert 'FWD' in result.per_position

        # Verify counts (2 GWs * 1 player per position = 2)
        for pos in ['GK', 'DEF', 'MID', 'FWD']:
            assert result.per_position[pos].n == 2

        # Verify MAE: abs(pred - actual) / n
        # pred = 5.0, actual varies by position
        # GK: actuals = [4, 4], pred = 5, error = [1, 1], MAE = 1
        # DEF: actuals = [6, 6], pred = 5, error = [1, 1], MAE = 1
        # MID: actuals = [8, 8], pred = 5, error = [3, 3], MAE = 3
        # FWD: actuals = [7, 7], pred = 5, error = [2, 2], MAE = 2
        expected_mae = {'GK': 1.0, 'DEF': 1.0, 'MID': 3.0, 'FWD': 2.0}
        for pos in ['GK', 'DEF', 'MID', 'FWD']:
            assert result.per_position[pos].n == 2
            assert abs(result.per_position[pos].mae - expected_mae[pos]) < 0.01

    def test_backtest_per_position_totals_match_overall(self):
        """Sum of per-position counts equals overall count."""
        mock_db = MagicMock()
        mock_xpts = MagicMock()
        mock_xpts.predict_player_gw = MagicMock(return_value=MagicMock(mean=5.0))

        # 20 players across 4 positions
        player_positions = {i: (i % 4) + 1 for i in range(100, 120)}

        # Actuals: all players score 4 in both GWs
        actuals = {1: {pid: 4 for pid in player_positions},
                   2: {pid: 4 for pid in player_positions}}

        runner = BacktestRunner(mock_db, mock_xpts)
        result = runner._test_xpts(list(player_positions.keys()), player_positions, 1, 2, actuals)

        # Sum of per-position counts should equal total predictions
        positions = ['GK', 'DEF', 'MID', 'FWD']
        # 20 players / 4 positions = 5 players per position
        # 5 players * 2 gw = 10 per position
        expected_per_pos = 10

        total_from_positions = sum(result.per_position[pos].n for pos in positions)
        # Total: 20 players * 2 gw = 40
        total_expected = 40

        assert total_from_positions == total_expected
        for pos in positions:
            assert result.per_position[pos].n == expected_per_pos