#!/usr/bin/env python3
"""
Refresh engine decision table from backtest.
Computes MAE/RMSE for xPts model vs baselines and stores the best choice in DB.
Usage:
    python scripts/refresh_engine.py --gw-start 1 --gw-end 14 --models xpts,season_avg
"""
import argparse
import subprocess
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from fpl_advisor.data.db import Database, EngineDecisionRepo
from fpl_advisor.domain.backtest import BacktestRunner
from fpl_advisor.domain.xpts import XptsEngine, SeasonAvgXptsEngine, NaiveBaseline
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.rules import get_rules_engine


def get_git_sha() -> str:
    """Get current git commit SHA."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True
        )
        return result.stdout.strip()[:12]
    except Exception:
        return "unknown"


def run_refresh(gw_start: int, gw_end: int, models: list, base_path: Path) -> None:
    """Run backtest and update engine_decision table."""
    print(f"=== Refreshing engine decisions ===")
    print(f"Gameweek range: {gw_start} - {gw_end}")
    print(f"Models: {models}")
    print()

    # Validate range has data
    if gw_start > gw_end:
        print(f"ERROR: gw_start ({gw_start}) > gw_end ({gw_end})")
        sys.exit(1)

    if gw_start < 1:
        print("ERROR: gw_start must be >= 1 (valid gameweeks)")
        sys.exit(1)

    db = Database(base_path / "data" / "fpl.db")
    repo = EngineDecisionRepo(db)

    # Check if we have actual data for the GW range
    finished_gws = db.get_finished_gameweeks()
    if not finished_gws:
        print("ERROR: No finished gameweeks in database")
        sys.exit(1)

    max_gw = max(finished_gws)
    print(f"Highest completed GW in DB: {max_gw}")

    if gw_start > max_gw:
        print(f"ERROR: gw_start ({gw_start}) > max finished GW ({max_gw})")
        sys.exit(1)

    if gw_end > max_gw:
        print(f"WARNING: gw_end ({gw_end}) > max completed GW ({max_gw})")
        print("Backtest will only use completed gameweeks that exist in DB.")

    # Check for player data in range
    gw_with_data = db.fetchall(
        "SELECT DISTINCT gameweek FROM player_gw WHERE gameweek BETWEEN ? AND ? LIMIT 1",
        (gw_start, min(gw_end, max_gw))
    )
    if not gw_with_data:
        print(f"ERROR: No player_gw data in GW range {gw_start}-{min(gw_end, max_gw)}")
        sys.exit(1)

    # Initialize models
    rules = get_rules_engine()
    fixtures_model = FixturesModel(db, rules)
    minutes_model = MinutesModel(db)

    # Get git SHA for provenance
    git_sha = get_git_sha()

    # Clear existing decisions (idempotent)
    repo.clear_all()
    print("Cleared existing engine_decision table")

    # Run backtest
    print(f"\nRunning backtest...")
    xpts_engine = XptsEngine(db, fixtures_model, minutes_model)

    runner = BacktestRunner(db, xpts_engine)
    # Override to only test specific models
    results = runner.run_backtest(gw_start, gw_end, models_to_test=models)

    # Store each model's result
    for model_name, result in results.models.items():
        print(f"\n{model_name}: MAE={result.mae:.4f}, RMSE={result.rmse:.4f}, "
              f"Spearman={result.spearman_rho:.4f}, n_gw={len(result.gameweeks)}")

        repo.upsert_engine(
            engine_name=model_name,
            mae=result.mae,
            rmse=result.rmse,
            spearman=result.spearman_rho,
            n_gw_tested=len(result.gameweeks),
            git_sha=git_sha
        )

    # Get best engine
    best = repo.get_best_engine()
    if best:
        print(f"\n=== ENGINE DECISION ===")
        print(f"Winner: {best.engine_name} (MAE={best.mae:.4f})")
        print(f"Computed at: {best.computed_at}")
        print(f"Git SHA: {best.git_sha}")
        print(f"N GW tested: {best.n_gw_tested}")
    else:
        print("\nERROR: No engine decision computed")
        sys.exit(1)

    print(f"\n=== Done ===")
    print(f"Table now has {len(db.fetchall('SELECT * FROM engine_decision'))} rows")


def main():
    parser = argparse.ArgumentParser(
        description="Refresh engine decision table from backtest"
    )
    parser.add_argument(
        "--gw-start", type=int, required=True,
        help="First gameweek to test (inclusive)"
    )
    parser.add_argument(
        "--gw-end", type=int, required=True,
        help="Last gameweek to test (inclusive)"
    )
    parser.add_argument(
        "--models", type=str, default="xpts,season_avg,naive_ep_next,naive_last_gw",
        help="Comma-separated list of models to test (default: all)"
    )

    args = parser.parse_args()
    models = [m.strip() for m in args.models.split(",")]

    base_path = Path(__file__).parent.parent
    run_refresh(args.gw_start, args.gw_end, models, base_path)


if __name__ == "__main__":
    main()