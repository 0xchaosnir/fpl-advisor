#!/usr/bin/env python3
"""Run blend curve diagnostic: weighted average of xpts and season_avg predictions."""
import argparse
import sys
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from fpl_advisor.data.db import Database
from fpl_advisor.domain.xpts import XptsEngine, SeasonAvgXptsEngine, NaiveBaseline
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import get_minutes_model
from fpl_advisor.domain.rules import get_rules_engine


def run_blend_curve(db: Database, gw_start: int, gw_end: int, step: float = 0.1) -> list:
    """Run blend curve: MAE for w in [0.0, 1.0] where blended = (1-w)*sa + w*xpts."""
    rules = get_rules_engine()
    fixtures_model = FixturesModel(db, rules)
    minutes_model = get_minutes_model(db)
    xpts_engine = XptsEngine(db, fixtures_model, minutes_model)
    sa_engine = SeasonAvgXptsEngine(db, fixtures_model, minutes_model)

    # Get players with actual stats
    all_players = db.fetchall('''
        SELECT DISTINCT pg.player_id
           FROM player_gw pg
           WHERE pg.gameweek BETWEEN ? AND ?
           AND pg.minutes > 0
    ''', (gw_start, gw_end))
    player_ids = [p['player_id'] for p in all_players]

    results = []
    for w in np.arange(0.0, 1.01, step):
        all_pred = []
        all_actual = []

        for gw in range(gw_start, gw_end + 1):
            for pid in player_ids:
                pgw = db.get_player_gw(pid, gw)
                if pgw and pgw.get('minutes', 0) > 0:
                    actual = pgw['points']

                    try:
                        xpts_pred = xpts_engine.predict_player_gw(pid, gw).mean
                        sa_pred = sa_engine.predict_player_gw(pid, gw).mean
                        blended = (1 - w) * sa_pred + w * xpts_pred
                        all_pred.append(blended)
                        all_actual.append(actual)
                    except Exception:
                        pass

        if all_pred:
            all_pred = np.array(all_pred)
            all_actual = np.array(all_actual)
            mae = float(np.mean(np.abs(all_pred - all_actual)))
            if len(all_pred) > 1:
                rho, _ = stats.spearmanr(all_pred, all_actual)
                spearman_rho = float(rho) if not np.isnan(rho) else 0.0
            else:
                spearman_rho = 0.0
            results.append((float(w), mae, spearman_rho))

    return results


def main():
    parser = argparse.ArgumentParser(description="Run blend curve diagnostic")
    parser.add_argument("--gw-start", type=int, default=1)
    parser.add_argument("--gw-end", type=int, default=14)
    parser.add_argument("--step", type=float, default=0.1)
    args = parser.parse_args()

    base_path = Path(__file__).parent.parent
    db = Database(base_path / "data" / "fpl.db")

    print(f"Running blend curve GW{args.gw_start}-GW{args.gw_end}...")
    results = run_blend_curve(db, args.gw_start, args.gw_end, args.step)

    print()
    print("| w   | MAE  | Spearman |")
    print("|-----|------|----------|")
    for w, mae, sp in results:
        print(f"| {w:.1f} | {mae:.3f} | {sp:.3f}    |")


if __name__ == "__main__":
    main()