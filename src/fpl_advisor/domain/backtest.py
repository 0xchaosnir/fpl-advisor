"""Backtest runner for xPts model."""
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np
from scipy import stats

from .xpts import XptsEngine, NaiveBaseline
from ..data.db import Database

POS_NAMES = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


@dataclass
class PositionMetrics:
    """Metrics for a single position."""
    position: str  # GK, DEF, MID, FWD
    n: int
    mae: float
    rmse: float
    spearman_rho: float


@dataclass
class BacktestResult:
    """Result of backtest for a single model."""
    model_name: str
    gameweeks: List[int]
    mae: float
    rmse: float
    spearman_rho: float
    spearman_p: float
    per_gw_mae: Dict[int, float]
    per_position: Dict[str, PositionMetrics]  # Position breakdown


@dataclass
class BacktestSummary:
    """Comparison of multiple models."""
    gameweeks_tested: List[int]
    models: Dict[str, BacktestResult]
    best_model: str
    recommendation: str


class BacktestRunner:
    """Run backtests comparing xPts models against baselines."""

    def __init__(self, db: Database, xpts_engine):
        self.db = db
        self.xpts = xpts_engine

    def run_backtest(
        self,
        start_gw: int,
        end_gw: int,
        models_to_test: Optional[List[str]] = None,
    ) -> BacktestSummary:
        """
        Run backtest over a range of gameweeks.

        Args:
            start_gw: First GW to test (inclusive)
            end_gw: Last GW to test (inclusive)
            models_to_test: List of model names to test
                ('xpts', 'ep_next', 'last_gw', 'season_avg')
        """
        if models_to_test is None:
            models_to_test = ['xpts', 'ep_next', 'last_gw', 'season_avg']

        # Get all players who played in this range with their positions
        all_players = self.db.fetchall(
            """SELECT DISTINCT pg.player_id, p.element_type
               FROM player_gw pg
               JOIN players p ON pg.player_id = p.player_id
               WHERE pg.gameweek BETWEEN ? AND ?
               AND pg.minutes > 0""",
            (start_gw, end_gw)
        )
        player_ids = [p["player_id"] for p in all_players]
        player_positions = {p["player_id"]: p["element_type"] for p in all_players}

        # Collect actual points
        actuals = {}
        for gw in range(start_gw, end_gw + 1):
            actuals[gw] = {}
            for pid in player_ids:
                stats = self.db.get_player_gw(pid, gw)
                if stats and stats.get("minutes", 0) > 0:
                    actuals[gw][pid] = stats["points"]

        # Run each model
        results = {}

        if 'xpts' in models_to_test:
            results['xpts'] = self._test_xpts(player_ids, player_positions, start_gw, end_gw, actuals)

        if 'ep_next' in models_to_test:
            baseline = NaiveBaseline(self.db, 'ep_next')
            results['ep_next'] = self._test_baseline(baseline, player_ids, player_positions, start_gw, end_gw, actuals)

        if 'last_gw' in models_to_test:
            baseline = NaiveBaseline(self.db, 'last_gw')
            results['last_gw'] = self._test_baseline(baseline, player_ids, player_positions, start_gw, end_gw, actuals)

        if 'season_avg' in models_to_test:
            baseline = NaiveBaseline(self.db, 'season_avg')
            results['season_avg'] = self._test_baseline(baseline, player_ids, player_positions, start_gw, end_gw, actuals)

        if 'season_avg_naive' in models_to_test:
            baseline = NaiveBaseline(self.db, 'season_avg')
            results['season_avg_naive'] = self._test_baseline(baseline, player_ids, player_positions, start_gw, end_gw, actuals)

        # Find best model by MAE
        best_model = min(results.keys(), key=lambda k: results[k].mae)

        # Generate recommendation
        xpts_mae = results.get('xpts', BacktestResult('', [], float('inf'), 0, 0, 1, {}, {})).mae
        ep_next_mae = results.get('ep_next', BacktestResult('', [], float('inf'), 0, 0, 1, {}, {})).mae
        last_gw_mae = results.get('last_gw', BacktestResult('', [], float('inf'), 0, 0, 1, {}, {})).mae

        if xpts_mae < ep_next_mae and xpts_mae < last_gw_mae:
            recommendation = f"xPts model beats baselines (MAE: {xpts_mae:.3f} vs ep_next: {ep_next_mae:.3f}, last_gw: {last_gw_mae:.3f}). Use xPts."
        else:
            best_base = 'ep_next' if ep_next_mae <= last_gw_mae else 'last_gw'
            recommendation = f"Baseline {best_base} beats xPts (xPts MAE: {xpts_mae:.3f}, {best_base} MAE: {min(ep_next_mae, last_gw_mae):.3f}). Fall back to {best_base}."

        return BacktestSummary(
            gameweeks_tested=list(range(start_gw, end_gw + 1)),
            models=results,
            best_model=best_model,
            recommendation=recommendation,
        )

    def _test_xpts(self, player_ids: List[int], player_positions: Dict[int, int],
                   start_gw: int, end_gw: int, actuals: Dict) -> BacktestResult:
        """Test xPts model."""
        predictions = {}
        for gw in range(start_gw, end_gw + 1):
            predictions[gw] = {}
            for pid in player_ids:
                if pid in actuals.get(gw, {}):
                    try:
                        est = self.xpts.predict_player_gw(pid, gw)
                        predictions[gw][pid] = est.mean
                    except Exception:
                        predictions[gw][pid] = 0.0

        return self._compute_metrics(predictions, actuals, player_positions, 'xpts', start_gw, end_gw)

    def _test_baseline(self, baseline, player_ids: List[int], player_positions: Dict[int, int],
                       start_gw: int, end_gw: int, actuals: Dict) -> BacktestResult:
        """Test a baseline model."""
        predictions = {}
        for gw in range(start_gw, end_gw + 1):
            predictions[gw] = {}
            for pid in player_ids:
                if pid in actuals.get(gw, {}):
                    predictions[gw][pid] = baseline.predict(pid, gw)

        method_name = baseline.method
        if method_name in ('ep_next', 'last_gw', 'season_avg'):
            method_name = method_name  # Keep as-is for display
        return self._compute_metrics(predictions, actuals, player_positions, method_name, start_gw, end_gw)

    def _compute_metrics(self, predictions: Dict, actuals: Dict, player_positions: Dict[int, int],
                         model_name: str, start_gw: int, end_gw: int) -> BacktestResult:
        """Compute MAE, RMSE, Spearman correlation per position."""
        all_pred = []
        all_actual = []
        per_gw_mae = {}

        # Per-position data
        position_pred = {pos: [] for pos in ("GK", "DEF", "MID", "FWD")}
        position_actual = {pos: [] for pos in ("GK", "DEF", "MID", "FWD")}

        for gw in range(start_gw, end_gw + 1):
            gw_pred = []
            gw_actual = []
            for pid, actual in actuals.get(gw, {}).items():
                pred = predictions.get(gw, {}).get(pid, 0.0)
                gw_pred.append(pred)
                gw_actual.append(actual)
                all_pred.append(pred)
                all_actual.append(actual)

                # Per-position tracking
                pos = POS_NAMES.get(player_positions.get(pid, 3), "MID")
                position_pred[pos].append(pred)
                position_actual[pos].append(actual)

            if gw_pred:
                per_gw_mae[gw] = float(np.mean(np.abs(np.array(gw_pred) - np.array(gw_actual))))
            else:
                per_gw_mae[gw] = 0.0

        all_pred = np.array(all_pred)
        all_actual = np.array(all_actual)

        if len(all_pred) == 0:
            return BacktestResult(model_name, [], 0, 0, 0, 1, {}, {})

        mae = float(np.mean(np.abs(all_pred - all_actual)))
        rmse = float(np.sqrt(np.mean((all_pred - all_actual) ** 2)))

        # Spearman rank correlation
        if len(all_pred) > 1:
            rho, p = stats.spearmanr(all_pred, all_actual)
            spearman_rho = float(rho) if not np.isnan(rho) else 0.0
            spearman_p = float(p) if not np.isnan(p) else 1.0
        else:
            spearman_rho = 0.0
            spearman_p = 1.0

        # Compute per-position metrics
        per_position = {}
        for pos in ("GK", "DEF", "MID", "FWD"):
            pred_arr = np.array(position_pred[pos])
            act_arr = np.array(position_actual[pos])
            n = len(pred_arr)

            if n == 0:
                per_position[pos] = PositionMetrics(
                    position=pos, n=0, mae=0.0, rmse=0.0, spearman_rho=0.0
                )
            else:
                pos_mae = float(np.mean(np.abs(pred_arr - act_arr)))
                pos_rmse = float(np.sqrt(np.mean((pred_arr - act_arr) ** 2)))
                if n > 1:
                    pos_rho, _ = stats.spearmanr(pred_arr, act_arr)
                    pos_spearman = float(pos_rho) if not np.isnan(pos_rho) else 0.0
                else:
                    pos_spearman = 0.0
                per_position[pos] = PositionMetrics(
                    position=pos, n=n, mae=pos_mae, rmse=pos_rmse, spearman_rho=pos_spearman
                )

        return BacktestResult(
            model_name=model_name,
            gameweeks=list(range(start_gw, end_gw + 1)),
            mae=mae,
            rmse=rmse,
            spearman_rho=spearman_rho,
            spearman_p=spearman_p,
            per_gw_mae=per_gw_mae,
            per_position=per_position,
        )