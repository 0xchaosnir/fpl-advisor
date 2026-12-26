#!/usr/bin/env python3
"""Compare XptsEngine vs Method E (A × p_start) on 2026-27 season data.

Task: XptsEngine vs Method E comparison on the current 2026-27 season.

Background: the multi-season vaastav backtest (2019-20 to 2025-26) validated
Method E (A × p_start) as the best simple method. The live default is
XptsEngine — but it was never tested on vaastav (needs DB inputs). This is
the direct comparison using 2026-27 data from the DB.

- DB path: data/fpl.db
- Season: current (2026-27). player_gw has GW1-16 (10,636 rows).
- For GW 5..16 (need >=3 prior appearances for reliability):
  - For each player with >=3 prior appearances (player_gw rows where
    gameweek < gw AND minutes > 0):
    - XptsEngine in backtest_mode=True: predict_player_gw(pid, gw).mean
    - Method E:
      - A = mean(player_gw.points where player_id=pid AND
                gameweek<gw AND minutes>0)
      - p_start = fraction of last 5 appearances with minutes >= 60
      - E = A × p_start
    - Actual: player_gw.points for (pid, gw), 0 if player didn't play
- Metrics per method: n, MAE, RMSE, Spearman
- Bootstrap 95% CI (gameweek blocks) for MAE(E) - MAE(Xpts)
- Captaincy: top-10 ownership pool per GW
  - Use players.selected (single current value from bootstrap-static)
  - Each method picks its top-1 within the pool
  - Actual points that GW (0 if the player didn't play)
  - Report per method: mean captain points per GW
  - Bootstrap CI (gameweek blocks) for captain(E) - captain(Xpts)
"""

import argparse
import sqlite3
import numpy as np
from scipy import stats
from dataclasses import dataclass
from typing import Dict, List, Tuple, Optional

from fpl_advisor.data.db import Database
from pathlib import Path
from fpl_advisor.domain.xpts import XptsEngine, PointEstimate
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.rules import get_rules_engine


@dataclass
class PredictionResult:
    """Result of a single player prediction."""
    player_id: int
    gw: int
    actual: float
    xpts_pred: float
    method_e_pred: float
    valid: bool  # True if player had >=3 prior appearances


@dataclass
class MethodMetrics:
    """Metrics for a prediction method."""
    n: int
    mae: float
    rmse: float
    spearman: float


def compute_method_e(db: Database, player_id: int, gw: int, prev_stats: List[Dict]) -> Tuple[float, float]:
    """Compute Method E prediction: A × p_start.

    A = mean(points from prior appearances with minutes > 0)
    p_start = fraction of last 5 appearances with minutes >= 60
    """
    if not prev_stats:
        return 0.0, 0.0

    # A = mean points from appearances
    points_list = [s["points"] for s in prev_stats]
    a = np.mean(points_list)

    # p_start = fraction of appearances with minutes >= 60 (last 5)
    last_5 = prev_stats[-5:] if len(prev_stats) >= 5 else prev_stats
    starts_with_60plus = sum(1 for s in last_5 if s.get("minutes", 0) >= 60)
    p_start = starts_with_60plus / len(last_5) if last_5 else 0.0

    return a, p_start


def get_player_prior_stats(db: Database, player_id: int, gw: int) -> List[Dict]:
    """Get player's prior gameweek stats (gameweek < gw AND minutes > 0)."""
    rows = db.fetchall('''
        SELECT gameweek, points, minutes, started
        FROM player_gw
        WHERE player_id = ? AND gameweek < ? AND minutes > 0
        ORDER BY gameweek
    ''', (player_id, gw))
    return list(rows)


def get_players_with_min_appearances(db: Database, gw: int, min_appearances: int = 3) -> List[int]:
    """Get players with at least min_appearances prior to gw."""
    rows = db.fetchall('''
        SELECT player_id
        FROM player_gw
        WHERE gameweek < ? AND minutes > 0
        GROUP BY player_id
        HAVING COUNT(*) >= ?
    ''', (gw, min_appearances))
    return [r["player_id"] for r in rows]


def compute_metrics(predictions: List[float], actuals: List[float]) -> MethodMetrics:
    """Compute MAE, RMSE, Spearman correlation."""
    preds = np.array(predictions)
    acts = np.array(actuals)

    mae = np.mean(np.abs(preds - acts))
    rmse = np.sqrt(np.mean((preds - acts) ** 2))

    if len(preds) > 2 and np.std(preds) > 0 and np.std(acts) > 0:
        spearman, _ = stats.spearmanr(preds, acts)
        if np.isnan(spearman):
            spearman = 0.0
    else:
        spearman = 0.0

    return MethodMetrics(
        n=len(preds),
        mae=mae,
        rmse=rmse,
        spearman=spearman
    )


def bootstrap_ci_gw_blocks(block_means: List[float], n_bootstrap: int = 1000,
                            ci: float = 0.95) -> Tuple[float, float]:
    """Bootstrap confidence interval resampling by gameweek blocks.

    Each GW block contributes its mean difference equally (one vote per GW).
    Resamples GW blocks, not individual rows, to respect within-GW correlation.
    """
    if len(block_means) < 2:
        return 0.0, 0.0

    block_means = np.array(block_means)
    if len(block_means) < 2:
        return 0.0, 0.0

    block_means = np.array(block_means)
    boot_means = []
    np.random.seed(42)

    for _ in range(n_bootstrap):
        sample = np.random.choice(block_means, size=len(block_means), replace=True)
        boot_means.append(np.mean(sample))

    lower = float(np.percentile(boot_means, (1 - ci) / 2 * 100))
    upper = float(np.percentile(boot_means, (1 + ci) / 2 * 100))

    return lower, upper


def gw_weighted_mae_diff(gw_results: Dict) -> float:
    """Compute GW-block weighted MAE difference (E - Xpts), equal weight per GW."""
    diffs = []
    for gw in sorted(gw_results):
        block = gw_results[gw]
        xpts_preds = np.array(block["xpts_preds"])
        e_preds = np.array(block["e_preds"])
        actuals = np.array(block["actuals"])
        mae_e = np.mean(np.abs(e_preds - actuals))
        mae_xpts = np.mean(np.abs(xpts_preds - actuals))
        diffs.append(mae_e - mae_xpts)
    return float(np.mean(diffs)) if diffs else 0.0


def get_top_10_ownership_players(db: Database, gw: int) -> List[Dict]:
    """Get top 10 ownership players from players table.

    Uses players.selected_by_percent as the single ownership value from
    bootstrap-static (current snapshot, identical across all GWs).
    """
    rows = db.fetchall('''
        SELECT player_id, web_name, element_type, team_id, selected_by_percent
        FROM players
        WHERE selected_by_percent IS NOT NULL
        ORDER BY selected_by_percent DESC
        LIMIT 10
    ''')
    return [dict(r) for r in rows]


def get_player_points(db: Database, player_id: int, gw: int) -> float:
    """Get a player's points for a gameweek, 0 if no record."""
    row = db.get_player_gw(player_id, gw)
    return float(row["points"]) if row else 0.0


def evaluate_captaincy(db: Database, gw: int, xpts_engine: XptsEngine,
                         players_pool: List[Dict]) -> Tuple[Dict, Dict, float, float]:
    """Evaluate captaincy selection for a gameweek.

    Each method picks its top-1 within the top-10 ownership pool.
    Returns (xpts_captain, e_captain, xpts_actual, e_actual)
    """
    # XptsEngine picks
    xpts_results = []
    for p in players_pool:
        pid = p["player_id"]
        prior_stats = get_player_prior_stats(db, pid, gw)
        if len(prior_stats) >= 3:
            est = xpts_engine.predict_player_gw(pid, gw)
            xpts_results.append((pid, est.mean))

    xpts_captain = max(xpts_results, key=lambda x: x[1])[0] if xpts_results else None

    # Method E picks
    e_results = []
    for p in players_pool:
        pid = p["player_id"]
        prior_stats = get_player_prior_stats(db, pid, gw)
        if len(prior_stats) >= 3:
            a, p_start = compute_method_e(db, pid, gw, prior_stats)
            e_pred = a * p_start
            e_results.append((pid, e_pred))

    e_captain = max(e_results, key=lambda x: x[1])[0] if e_results else None

    # Actual points
    xpts_actual = get_player_points(db, xpts_captain, gw) if xpts_captain else 0.0
    e_actual = get_player_points(db, e_captain, gw) if e_captain else 0.0

    return xpts_captain, e_captain, xpts_actual, e_actual


def run_comparison(db_path: str, gw_start: int = 5, gw_end: int = 16,
                   min_prior_gws: int = 3) -> Dict:
    """Run the full comparison between XptsEngine and Method E."""

    # Initialize models
    db = Database(Path(db_path))
    fixtures_model = FixturesModel(db)
    minutes_model = MinutesModel(db)
    rules_engine = get_rules_engine()

    xpts_engine = XptsEngine(db, fixtures_model, minutes_model, backtest_mode=True)

    # Storage for results
    xpts_predictions = []
    e_predictions = []
    actuals = []
    valid_players = []  # For Spearman calculation

    # Player-level metrics per GW
    gw_results = {}

    print(f"Comparing XptsEngine vs Method E for GW {gw_start}..{gw_end}")
    print(f"Requirement: >= {min_prior_gws} prior appearances with minutes > 0\n")

    for gw in range(gw_start, gw_end + 1):
        # Get players with sufficient history
        players = get_players_with_min_appearances(db, gw, min_prior_gws)

        gw_xpts_preds = []
        gw_e_preds = []
        gw_actuals = []

        for pid in players:
            # Get prior stats (before gw, with minutes > 0)
            prev_stats = get_player_prior_stats(db, pid, gw)

            # Get actual points
            actual = get_player_points(db, pid, gw)

            # Xpts prediction
            try:
                xpts_pred = xpts_engine.predict_player_gw(pid, gw).mean
            except Exception:
                xpts_pred = 0.0

            # Method E prediction
            a, p_start = compute_method_e(db, pid, gw, prev_stats)
            e_pred = a * p_start

            gw_xpts_preds.append(xpts_pred)
            gw_e_preds.append(e_pred)
            gw_actuals.append(actual)

        xpts_predictions.extend(gw_xpts_preds)
        e_predictions.extend(gw_e_preds)
        actuals.extend(gw_actuals)

        gw_results[gw] = {
            "n": len(gw_xpts_preds),
            "xpts_preds": gw_xpts_preds,
            "e_preds": gw_e_preds,
            "actuals": gw_actuals
        }

        print(f"GW{gw}: {len(players)} players")

    # Compute metrics
    xpts_metrics = compute_metrics(xpts_predictions, actuals)
    e_metrics = compute_metrics(e_predictions, actuals)

    # Difference metrics
    diffs_xpts = [x - a for x, a in zip(xpts_predictions, actuals)]
    diffs_e = [e - a for e, a in zip(e_predictions, actuals)]

    # Row-weighted MAE difference (all 4522 rows)
    mae_diff_row_weighted = e_metrics.mae - xpts_metrics.mae

    # GW-block weighted MAE difference (equal weight per GW)
    mae_diff_gw_weighted = gw_weighted_mae_diff(gw_results)

    # Bootstrap CI for MAE difference using GW-block resampling
    mae_diffs_blocks = []
    for gw in sorted(gw_results):
        block = gw_results[gw]
        xpts_preds = np.array(block["xpts_preds"])
        e_preds = np.array(block["e_preds"])
        actuals = np.array(block["actuals"])
        mae_e = np.mean(np.abs(e_preds - actuals))
        mae_xpts = np.mean(np.abs(xpts_preds - actuals))
        mae_diffs_blocks.append(mae_e - mae_xpts)

    ci_lower, ci_upper = bootstrap_ci_gw_blocks(mae_diffs_blocks)

    print(f"\n{'='*60}")
    print("RESULTS")
    print(f"{'='*60}")

    print(f"\nXptsEngine:")
    print(f"  n: {xpts_metrics.n}")
    print(f"  MAE: {xpts_metrics.mae:.4f}")
    print(f"  RMSE: {xpts_metrics.rmse:.4f}")
    print(f"  Spearman: {xpts_metrics.spearman:.4f}")

    print(f"\nMethod E (A × p_start):")
    print(f"  n: {e_metrics.n}")
    print(f"  MAE: {e_metrics.mae:.4f}")
    print(f"  RMSE: {e_metrics.rmse:.4f}")
    print(f"  Spearman: {e_metrics.spearman:.4f}")

    print(f"\nDifference (E - Xpts):")
    print(f"  MAE (row-weighted): {mae_diff_row_weighted:.4f}")
    print(f"  MAE (GW-weighted):  {mae_diff_gw_weighted:.4f}")
    print(f"  Bootstrap 95% CI (GW blocks): [{ci_lower:.4f}, {ci_upper:.4f}]")
    print(f"  {'XptsEngine BETTER' if mae_diff_row_weighted > 0 else 'Method E BETTER' if mae_diff_row_weighted < 0 else 'TIED'}")

    # Captaincy analysis
    print(f"\n{'='*60}")
    print("CAPTAINCY ANALYSIS (Top-10 Ownership Pool)")
    print(f"{'='*60}")

    cap_xpts_points = []
    cap_e_points = []

    for gw in range(gw_start, gw_end + 1):
        players_pool = get_top_10_ownership_players(db, gw)
        if len(players_pool) < 3:
            continue

        xpts_c, e_c, xpts_act, e_act = evaluate_captaincy(db, gw, xpts_engine, players_pool)
        cap_xpts_points.append(xpts_act)
        cap_e_points.append(e_act)

        print(f"GW{gw}: Xpts picks {xpts_c}, E picks {e_c} -> Xpts={xpts_act:.1f}, E={e_act:.1f}")

    # Captaincy metrics
    cap_xpts_mean = np.mean(cap_xpts_points) if cap_xpts_points else 0.0
    cap_e_mean = np.mean(cap_e_points) if cap_e_points else 0.0
    cap_diff = cap_e_mean - cap_xpts_mean

    # Bootstrap CI for captaincy difference (12 GW blocks)
    if len(cap_xpts_points) >= 2:
        cap_diffs = [e - x for e, x in zip(cap_e_points, cap_xpts_points)]
        cap_ci_lower, cap_ci_upper = bootstrap_ci_gw_blocks(cap_diffs)

    print(f"\nCaptaincy Mean Points:")
    print(f"  Xpts: {cap_xpts_mean:.4f}")
    print(f"  E: {cap_e_mean:.4f}")
    print(f"  Difference (E - Xpts): {cap_diff:.4f}")
    print(f"  Bootstrap 95% CI: [{cap_ci_lower:.4f}, {cap_ci_upper:.4f}]")

    return {
        "gw_results": gw_results,
        "xpts_metrics": xpts_metrics,
        "e_metrics": e_metrics,
        "mae_diff_row_weighted": mae_diff_row_weighted,
        "mae_diff_gw_weighted": mae_diff_gw_weighted,
        "ci": (ci_lower, ci_upper),
        "captaincy": {
            "xpts_mean": cap_xpts_mean,
            "e_mean": cap_e_mean,
            "diff": cap_diff,
            "ci": (cap_ci_lower, cap_ci_upper)
        }
    }


def main():
    parser = argparse.ArgumentParser(description="Compare XptsEngine vs Method E")
    parser.add_argument("--db", default="data/fpl.db", help="Database path")
    parser.add_argument("--gw-start", type=int, default=5, help="Start gameweek")
    parser.add_argument("--gw-end", type=int, default=16, help="End gameweek")
    parser.add_argument("--min-gws", type=int, default=3, help="Minimum prior appearances required")
    args = parser.parse_args()

    results = run_comparison(args.db, args.gw_start, args.gw_end, args.min_gws)

    print(f"\n{'='*60}")
    print("SUMMARY")
    print(f"{'='*60}")
    print(f"\nOverall Prediction (GW{args.gw_start}-{args.gw_end}):")
    print(f"  XptsEngine MAE: {results['xpts_metrics'].mae:.4f}")
    print(f"  Method E MAE: {results['e_metrics'].mae:.4f}")
    print(f"  MAE Difference (row-weighted): {results['mae_diff_row_weighted']:.4f}")
    print(f"  MAE Difference (GW-weighted):  {results['mae_diff_gw_weighted']:.4f}")
    if results['mae_diff_row_weighted'] > 0:
        print(f"  XptsEngine wins by {results['mae_diff_row_weighted']:.4f} MAE (row-weighted)")
    elif results['mae_diff_row_weighted'] < 0:
        print(f"  Method E wins by {-results['mae_diff_row_weighted']:.4f} MAE (row-weighted)")
    else:
        print(f"  Methods are tied")

    print(f"\nCaptaincy:")
    print(f"  XptsEngine mean captain points: {results['captaincy']['xpts_mean']:.4f}")
    print(f"  Method E mean captain points: {results['captaincy']['e_mean']:.4f}")


if __name__ == "__main__":
    main()