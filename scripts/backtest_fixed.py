#!/usr/bin/env python3
"""Fixed backtest runner - GW5-14, same window, same player filter, same n.

Runs three engines in backtest mode:
- NaiveBaseline(season_avg): PPG from player_gw rows with gameweek < gw only
- XptsEngine: full component model in backtest_mode
- SeasonAvgXptsEngine: season_avg × minutes × fixture_factor in backtest_mode

Prints n, MAE, RMSE, Spearman, and bootstrap 95% CI for MAE difference vs naive.
"""
import asyncio
import sys
import sqlite3
import numpy as np
from scipy import stats
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from fpl_advisor.config import load_settings, load_rules
from fpl_advisor.paths import get_paths
from fpl_advisor.clock import SystemClock, set_clock
from fpl_advisor.services.context import ServiceContext, set_context
from fpl_advisor.data.db import Database
from fpl_advisor.data.raw_store import RawStore
from fpl_advisor.data.fetcher import FplFetcher
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.xpts import XptsEngine, SeasonAvgXptsEngine, NaiveBaseline


async def run_backtest():
    print("=" * 70)
    print("BACKTEST FIXED - GW5-14, SAME WINDOW, SAME FILTER, SAME N")
    print("=" * 70)

    # Load settings
    settings = load_settings()
    rules = load_rules()
    paths = get_paths()

    clock = SystemClock()
    set_clock(clock)

    db = Database(paths.db_file)
    raw_store = RawStore(paths)
    fetcher = FplFetcher()

    ctx = ServiceContext(
        settings=settings,
        rules=rules,
        paths=paths,
        clock=clock,
        db=db,
        raw_store=raw_store,
        fetcher=fetcher,
        validator=None,
    )
    set_context(ctx)

    # Snapshot coverage check
    with db._conn() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT MIN(ts) FROM snapshots')
        earliest = cursor.fetchone()[0]
        print(f"Earliest snapshot: {earliest}")

        cursor.execute('SELECT ts FROM snapshots ORDER BY ts')
        snapshots = [r[0] for r in cursor.fetchall()]
        print(f"Snapshot count: {len(snapshots)}")

        # Check ep_next coverage
        # Snapshots are per-fetch, not per-GW, so ep_next not available per GW
        print("ep_next coverage: SNAPSHOTS ARE PER-FETCH NOT PER-GW - EXCLUDED")

        print()

        # Same player filter as original backtest
        cursor.execute('''
            SELECT DISTINCT pg.player_id, p.element_type
            FROM player_gw pg
            JOIN players p ON pg.player_id = p.player_id
            WHERE pg.gameweek BETWEEN 5 AND 14 AND pg.minutes > 0
        ''')
        players = cursor.fetchall()
        player_ids = [r[0] for r in players]
        print(f"Player count (GW5-14, mins>0): {len(player_ids)}")

        # Collect actuals
        actuals = {}
        for gw in range(5, 15):
            actuals[gw] = {}
            cursor.execute('SELECT player_id, points FROM player_gw WHERE gameweek = ? AND minutes > 0', (gw,))
            for pid, pts in cursor.fetchall():
                actuals[gw][pid] = pts

    n_total = sum(len(actuals[gw]) for gw in range(5, 15))
    print(f"Total predictions (n): {n_total}")

    # 1. FIXED NaiveBaseline season_avg (PPG from prev GWs only)
    predictions_sa = {}
    for gw in range(5, 15):
        predictions_sa[gw] = {}
        for pid in actuals[gw].keys():
            rows = db.fetchall('SELECT points FROM player_gw WHERE player_id = ? AND gameweek < ? AND minutes > 0', (pid, gw))
            prev = [r["points"] for r in rows]
            ppg = sum(p for p in prev) / len(prev) if prev else 0
            predictions_sa[gw][pid] = ppg

    # 2. XptsEngine (full component model) in backtest mode
    fixtures_model = FixturesModel(db)
    minutes_model = MinutesModel(db)
    xpts_engine = XptsEngine(db, fixtures_model, minutes_model, backtest_mode=True)

    predictions_xpts = {}
    for gw in range(5, 15):
        predictions_xpts[gw] = {}
        for pid in actuals[gw].keys():
            est = xpts_engine.predict_player_gw(pid, gw)
            predictions_xpts[gw][pid] = est.mean

    # 3. SeasonAvgXptsEngine in backtest mode
    season_engine = SeasonAvgXptsEngine(db, fixtures_model, minutes_model, backtest_mode=True)

    predictions_savg = {}
    for gw in range(5, 15):
        predictions_savg[gw] = {}
        for pid in actuals[gw].keys():
            est = season_engine.predict_player_gw(pid, gw)
            predictions_savg[gw][pid] = est.mean

    # 4. FIXED NaiveBaseline season_avg (PPG from prev GWs only)
    predictions_sa = {}
    for gw in range(5, 15):
        predictions_sa[gw] = {}
        for pid in actuals[gw].keys():
            rows = db.fetchall('SELECT points FROM player_gw WHERE player_id = ? AND gameweek < ? AND minutes > 0', (pid, gw))
            prev = [r["points"] for r in rows]
            ppg = sum(p for p in prev) / len(prev) if prev else 0
            predictions_sa[gw][pid] = ppg

    # Compute metrics
    import numpy as np
    from scipy import stats

    def compute_metrics(predictions, name):
        all_pred = []
        all_actual = []
        for gw in range(5, 15):
            for pid, actual in actuals[gw].items():
                pred = predictions.get(gw, {}).get(pid, 0)
                all_pred.append(pred)
                all_actual.append(actual)

        all_pred = np.array(all_pred)
        all_actual = np.array(all_actual)

        mae = float(np.mean(np.abs(all_pred - all_actual)))
        rmse = float(np.sqrt(np.mean((all_pred - all_actual) ** 2)))
        rho, p = stats.spearmanr(all_pred, all_actual)
        spearman = float(rho) if not np.isnan(rho) else 0.0

        return mae, rmse, spearman, len(all_pred), all_pred

    # Bootstrap 95% CI for MAE difference vs naive
    def bootstrap_ci(pred_naive, pred_other, actual, n_bootstrap=1000):
        diffs = []
        n = len(actual)
        for _ in range(1000):
            idx = np.random.choice(n, n, replace=True)
            mae_naive = np.mean(np.abs(np.array(naive_pred)[idx] - np.array(actual)[idx]))
            mae_other = np.mean(np.abs(np.array(other_pred)[idx] - np.array(actual)[idx]))
            diffs.append(mae_other - mae_naive)
        ci_low = np.percentile(diffs, 2.5)
        ci_high = np.percentile(diffs, 97.5)
        return ci_low, ci_high

    # Collect predictions
    naive_pred = []
    xpts_pred = []
    savg_pred = []
    actual_list = []

    for gw in range(5, 15):
        for pid, actual in actuals[gw].items():
            naive_pred.append(predictions_sa[gw].get(pid, 0))
            xpts_pred.append(xpts_engine.predict_player_gw(pid, gw).mean)
            savg_pred.append(season_engine.predict_player_gw(pid, gw).mean)
            actual_list.append(actual)

    print("\n=== BACKTEST RESULTS (GW5-14) ===")
    print(f"{'Engine':<25} {'MAE':>8} {'RMSE':>8} {'Spearman':>10} {'n':>6}")
    print("-" * 60)

    engines = [
        ("NaiveBaseline(season_avg)", predictions_sa),
        ("XptsEngine", predictions_xpts),
        ("SeasonAvgXptsEngine", predictions_savg),
    ]

    results = {}
    for name, preds_dict in engines:
        all_pred = []
        all_actual = []
        for gw in range(5, 15):
            for pid, actual in actuals[gw].items():
                all_pred.append(preds_dict[gw].get(pid, 0))
                all_actual.append(actual)

        all_pred = np.array(all_pred)
        all_actual = np.array(all_actual)

        mae = float(np.mean(np.abs(all_pred - all_actual)))
        rmse = float(np.sqrt(np.mean((all_pred - all_actual) ** 2)))
        rho, p = stats.spearmanr(all_pred, all_actual)
        spearman = float(rho) if not np.isnan(rho) else 0.0
        n = len(all_pred)

        results[name] = (mae, rmse, spearman, n, all_pred)
        print(f"{name:<25} {mae:>8.4f} {rmse:>8.4f} {spearman:>10.4f} {n:>6}")

    # Bootstrap CI for MAE differences vs naive
    print("\n=== BOOTSTRAP 95% CI FOR MAE DIFFERENCE VS NAIVE ===")
    naive_pred = results["NaiveBaseline(season_avg)"][4]
    all_actual_arr = np.array([actual for gw in range(5, 15) for actual in actuals[gw].values()])

    for name in ["XptsEngine", "SeasonAvgXptsEngine"]:
        diffs = []
        for _ in range(1000):
            idx = np.random.choice(len(naive_pred), len(naive_pred), replace=True)
            mae_naive = np.mean(np.abs(np.array(naive_pred)[idx] - np.array([actual for gw in range(5, 15) for actual in actuals[gw].values()])[idx]))
            mae_other = np.mean(np.abs(np.array(results[name][4])[idx] - np.array([actual for gw in range(5, 15) for actual in actuals[gw].values()])[idx]))
            diffs.append(mae_other - mae_naive)
        ci_low = np.percentile(diffs, 2.5)
        ci_high = np.percentile(diffs, 97.5)
        print(f"  {name} - Naive: [{ci_low:.4f}, {ci_high:.4f}]")


if __name__ == "__main__":
    asyncio.run(run_backtest())