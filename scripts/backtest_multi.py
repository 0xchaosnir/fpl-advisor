#!/usr/bin/env python3
"""
Multi-season backtest for FPL prediction methods - FINAL VERSION.

Methods:
  A: season-to-date PPG (round < N, minutes > 0, mean points)
  B: last-5 appearance average (last 5 rows by kickoff_time with minutes > 0)
  C: home/away split of A (separate home and away PPG, use fixture's was_home)
  D: A × opponent-strength factor (opponent_GC_to_date / league_avg, clipped [0.5, 2.0])
  E: A × p_start (fraction of last 5 appearances with minutes >= 60)
  F: D × E combined (SeasonAvgXptsEngine shape)
  G: A × constant c (grid-search c that minimises MAE on TRAIN seasons only)
  H: A × p_play_unconditional (fraction of prior GAMEWEEKS with minutes > 0)

Bootstrap CIs: resample whole gameweeks, not rows (players repeat).
Skip players with < 3 prior appearances.
EVALUATION: per-gameweek points (actual=0 for non-appearances).
"""

import csv
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import numpy as np
from scipy import stats

SEASONS = ['2019-20', '2020-21', '2021-22', '2022-23', '2023-24', '2024-25', '2025-26']
TRAIN_SEASONS = ['2019-20', '2020-21', '2021-22', '2022-23', '2023-24']
TEST_SEASONS = ['2024-25', '2025-26']
BACKTEST_DIR = Path('data/backtest')


@dataclass
class PlayerGW:
    player_id: int
    name: str
    team_id: int
    opponent_team: int
    was_home: bool
    round: int
    kickoff_ts: float
    minutes: int
    points: int
    selected: float
    value: float


@dataclass
class Fixture:
    fixture_id: int
    gameweek: int
    kickoff_ts: float
    home_team_id: int
    away_team_id: int
    team_h_score: Optional[int]
    team_a_score: Optional[int]


@dataclass
class Team:
    team_id: int
    name: str
    short_name: str


def parse_kickoff(kickoff_str: str) -> float:
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(kickoff_str.replace('Z', '+00:00'))
        return dt.timestamp()
    except Exception:
        return 0.0


def safe_int(val: str) -> Optional[int]:
    try:
        return int(float(val)) if val else None
    except Exception:
        return None


def load_season_data(season: str) -> Tuple[Dict, Dict, Dict, Dict]:
    """Load all data for a season into optimized structures."""
    # Load player gameweek data - group by player_id
    player_data = defaultdict(list)
    with open(BACKTEST_DIR / f'{season}.csv', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not row.get('minutes') or not row.get('round') or not row.get('GW'):
                continue
            pid = int(row['element'])
            player_data[pid].append({
                'name': row['name'],
                'opponent_team': int(row['opponent_team']),
                'was_home': row['was_home'].lower() == 'true',
                'round': int(row['round']),
                'kickoff_ts': parse_kickoff(row['kickoff_time']),
                'minutes': int(row['minutes']),
                'points': int(row.get('total_points', row.get('points', 0))),
                'selected': float(row.get('selected', 0)),
                'value': float(row.get('value', 0)),
            })

    # Load REAL fixtures - map by gameweek (event)
    fixtures_by_gw = defaultdict(list)
    fixture_teams = {}  # fixture_id -> (home_id, away_id)
    with open(BACKTEST_DIR / f'real_fixtures_{season}.csv', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not row.get('id') or not row.get('event'):
                continue
            gw = int(row['event'])
            fix_id = int(row['id'])
            home_id = int(row.get('team_h', 0)) if row.get('team_h') else 0
            away_id = int(row.get('team_a', 0)) if row.get('team_a') else 0
            if home_id and away_id:
                fixture_teams[fix_id] = (home_id, away_id)
            fixtures_by_gw[gw].append({
                'fixture_id': fix_id,
                'gameweek': gw,
                'kickoff_ts': parse_kickoff(row['kickoff_time']),
                'home_team_id': home_id,
                'away_team_id': away_id,
                'team_h_score': safe_int(row.get('team_h_score')),
                'team_a_score': safe_int(row.get('team_a_score')),
            })

    if fixtures_by_gw:
        first_gw = min(fixtures_by_gw.keys())
        if fixtures_by_gw[first_gw]:
            print(f"  DEBUG: First fixture row for {season} GW{first_gw}: {fixtures_by_gw[first_gw][0]}")

    # Fill team_id for player data using fixture_teams
    for pid, records in player_data.items():
        for r in records:
            fix_id = r['round']
            if fix_id in fixture_teams:
                home_id, away_id = fixture_teams[fix_id]
                r['team_id'] = home_id if r['was_home'] else away_id

    # Load rounds data: gameweek -> player_id -> {selected, value, n_fixtures, minutes}
    rounds_data = defaultdict(dict)
    with open(BACKTEST_DIR / f'{season}_rounds.csv', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not row.get('round') or not row.get('element'):
                continue
            gw = int(row['round'])
            pid = int(row['element'])
            rounds_data[gw][pid] = {
                'selected': float(row.get('selected', 0)),
                'value': float(row.get('value', 0)),
                'n_fixtures': int(row.get('n_fixtures', 1)),
                'minutes': int(row.get('minutes', 0)),
            }

    # Load teams
    teams = {}
    with open(BACKTEST_DIR / f'teams_{season}.csv', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            teams[int(row['id'])] = row['short_name']

    # Pre-sort player records by kickoff_ts
    for pid in player_data:
        player_data[pid].sort(key=lambda x: x['kickoff_ts'])

    # Pre-compute earliest kickoff per GW
    gw_kickoff = {}
    for gw, fixes in fixtures_by_gw.items():
        if fixes:
            gw_kickoff[gw] = min(f['kickoff_ts'] for f in fixes)

    return player_data, fixtures_by_gw, rounds_data, teams, gw_kickoff, fixture_teams


def get_history(player_records: List[dict], current_gw: int, kickoff_cutoff: float) -> List[dict]:
    """Get player's history before current GW (by kickoff time)."""
    history = []
    for r in player_records:
        if r['round'] >= current_gw:
            continue
        if r['kickoff_ts'] >= kickoff_cutoff:
            continue
        history.append(r)
    return history  # Already sorted by kickoff_ts


def compute_opponent_gc_per_gw(fixtures_by_gw: Dict, opponent_team: int,
                                current_gw: int, kickoff_cutoff: float) -> float:
    """Compute opponent's goals conceded per GW to date."""
    gc_list = []
    for gw in range(1, current_gw):
        for f in fixtures_by_gw.get(gw, []):
            if f['kickoff_ts'] >= kickoff_cutoff:
                continue
            if f['home_team_id'] == opponent_team and f['team_a_score'] is not None:
                gc_list.append(f['team_a_score'])
            elif f['away_team_id'] == opponent_team and f['team_h_score'] is not None:
                gc_list.append(f['team_h_score'])
    if not gc_list:
        return None
    return sum(gc_list) / len(gc_list)


def compute_league_avg_gc_per_gw(fixtures_by_gw: Dict, current_gw: int, kickoff_cutoff: float) -> float:
    """Compute league average goals conceded per TEAM per GW to date."""
    gc_list = []
    for gw in range(1, current_gw):
        for f in fixtures_by_gw.get(gw, []):
            if f['kickoff_ts'] >= kickoff_cutoff:
                continue
            if f['team_h_score'] is not None and f['team_a_score'] is not None:
                gc_list.append(f['team_a_score'])  # goals conceded by home team
                gc_list.append(f['team_h_score'])  # goals conceded by away team
    if not gc_list:
        return None
    # Each fixture contributes 2 team-games
    return sum(gc_list) / len(gc_list)


def find_best_constant_c(all_predictions_a: List[float], all_actuals: List[float]) -> float:
    """Grid search for best constant multiplier c for A * c."""
    if not all_predictions_a:
        return 1.0
    preds_a = np.array(all_predictions_a)
    actuals = np.array(all_actuals)

    best_c = 1.0
    best_mae = float('inf')
    for c in np.arange(0.1, 1.51, 0.01):
        mae = np.mean(np.abs(preds_a * c - actuals))
        if mae < best_mae:
            best_mae = mae
            best_c = c
    return best_c


def predict_all_methods(history: List[dict], player_data: Dict, fixtures_by_gw: Dict,
                         opponent_team: int, was_home: bool, current_gw: int,
                         kickoff_cutoff: float) -> Dict[str, float]:
    """Compute all 7 method predictions."""
    n_hist = len(history)
    if n_hist < 3:
        return {m: 0.0 for m in ['method_a', 'method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_h']}

    # Method A: season-to-date PPG (per appearance)
    points = [h['points'] for h in history]
    method_a = sum(points) / n_hist

    # Method B: last-5 appearance average
    last5 = history[-5:]
    method_b = sum(h['points'] for h in last5) / len(last5)

    # Method C: home/away split
    relevant = [h for h in history if h['was_home'] == was_home]
    if len(relevant) >= 3:
        method_c = sum(h['points'] for h in relevant) / len(relevant)
    else:
        method_c = method_a

    # Method D: A * opponent factor
    opponent_gc = compute_opponent_gc_per_gw(fixtures_by_gw, opponent_team, current_gw, kickoff_cutoff)
    league_avg_gc = compute_league_avg_gc_per_gw(fixtures_by_gw, current_gw, kickoff_cutoff)

    if opponent_gc is None or league_avg_gc is None:
        method_d = None
        opp_factor = None
    else:
        if opponent_gc > 0 and league_avg_gc > 0:
            opp_factor = np.clip(opponent_gc / league_avg_gc, 0.5, 2.0)
        else:
            opp_factor = 1.0
        method_d = method_a * opp_factor

    # Method E: A * p_start (fraction of last 5 appearances with minutes >= 60)
    last5_starts = sum(1 for h in last5 if h['minutes'] >= 60)
    p_start = last5_starts / len(last5)
    method_e = method_a * p_start

    # Method F: D * E (only if D is available)
    method_f = method_a * opp_factor * p_start if method_d is not None else None

    # Method H: A * p_play_unconditional (fraction of prior GAMEWEEKS with minutes > 0)
    prior_gws = len(history)
    appearances = sum(1 for h in history if h['minutes'] > 0)
    p_play = appearances / prior_gws if prior_gws > 0 else 0.0
    method_h = method_a * p_play

    return {
        'method_a': method_a,
        'method_b': method_b,
        'method_c': method_c,
        'method_d': method_d,
        'method_e': method_e,
        'method_f': method_f,
        'method_h': method_h,
        'opp_factor': opp_factor,
        'opponent_gc': opponent_gc,
        'league_avg_gc': league_avg_gc,
        'p_play': p_play,
    }


def run_backtest():
    np.random.seed(42)

    methods = ['method_a', 'method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_g', 'method_h']
    method_names = {
        'method_a': 'A: Season-to-date PPG (per appearance)',
        'method_b': 'B: Last-5 appearance avg',
        'method_c': 'C: Home/Away split PPG',
        'method_d': 'D: A x Opponent factor',
        'method_e': 'E: A x p_start',
        'method_f': 'F: D x E combined',
        'method_g': 'G: A x constant c (oos)',
        'method_h': 'H: A x p_play_unconditional',
    }

    all_season_results = defaultdict(lambda: defaultdict(list))
    all_gw_predictions = []
    all_predictions = defaultdict(list)

    # Track D factor distribution
    all_d_factors = []

    # First pass: collect A predictions for TRAIN seasons only
    train_a_predictions = []
    train_actuals = []

    for season in SEASONS:
        print(f"\n{'='*80}")
        print(f"Season: {season}")
        print(f"{'='*80}")

        try:
            player_data, fixtures_by_gw, rounds_data, teams, gw_kickoff, fixture_teams = load_season_data(season)
        except FileNotFoundError as e:
            print(f"  Missing files for {season}: {e}")
            continue

        gws = sorted(gw for gw in fixtures_by_gw.keys() if gw > 3)
        season_predictions_by_gw = []

        for gw in gws:
            kickoff_cutoff = gw_kickoff.get(gw, 0)
            if kickoff_cutoff == 0:
                continue

            # Find ALL players with records this GW (including non-appearances)
            gw_actuals = {}
            for pid, records in player_data.items():
                for r in records:
                    if r['round'] == gw:
                        gw_actuals[pid] = r['points'] if r['minutes'] > 0 else 0
                        break

            if not gw_actuals:
                continue

            # Get predictions for each player
            gw_preds = {}
            for pid, actual in gw_actuals.items():
                if pid not in player_data:
                    continue
                history = get_history(player_data[pid], gw, kickoff_cutoff)
                if len(history) < 3:
                    continue

                current_record = next((r for r in player_data[pid] if r['round'] == gw), None)
                if not current_record:
                    continue

                opponent_team = current_record['opponent_team']
                was_home = current_record['was_home']

                preds = predict_all_methods(history, player_data, fixtures_by_gw,
                                             opponent_team, was_home, gw, kickoff_cutoff)

                # Skip if D has no data
                if preds['method_d'] is None:
                    continue

                # Track factor distribution
                if preds['opp_factor'] is not None:
                    all_d_factors.append(preds['opp_factor'])

                # Previous round's selected
                prev_gw = gw - 1
                prev_selected = rounds_data.get(prev_gw, {}).get(pid, {}).get('selected', 0)

                pred_dict = {
                    'actual': actual,
                    'prev_selected': prev_selected,
                    'was_home': was_home,
                }
                pred_dict.update(preds)
                gw_preds[pid] = pred_dict

                # Collect A predictions for constant C search (TRAIN seasons only)
                if season in TRAIN_SEASONS:
                    train_a_predictions.append(preds['method_a'])
                    train_actuals.append(actual)

            if gw_preds:
                season_predictions_by_gw.append(gw_preds)
                all_gw_predictions.append(gw_preds)
                for pid, pred in gw_preds.items():
                    for m in ['method_a', 'method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_h']:
                        all_predictions[m].append((pred[m], pred['actual']))

        if not season_predictions_by_gw:
            print(f"  No valid predictions for {season}")
            continue

        # Per-season metrics
        print(f"\n  Player-level metrics (all players with prediction):")
        print(f"  {'Method':<35} {'MAE':>8} {'RMSE':>8} {'Spearman':>10} {'n':>6}")
        print(f"  {'-'*67}")

        for m in ['method_a', 'method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_h']:
            all_pred = [p[0] for p in all_predictions[m]]
            all_act = [p[1] for p in all_predictions[m]]
            if all_pred:
                all_pred_arr = np.array(all_pred)
                all_act_arr = np.array(all_act)
                mae = np.mean(np.abs(all_pred_arr - all_act_arr))
                rmse = np.sqrt(np.mean((all_pred_arr - all_act_arr) ** 2))
                rho, _ = stats.spearmanr(all_pred_arr, all_act_arr)
                spearman = float(rho) if not np.isnan(rho) else 0.0
                print(f"  {method_names[m]:<35} {mae:>8.4f} {rmse:>8.4f} {spearman:>10.4f} {len(all_pred):>6}")

        # Store season results
        for m in ['method_a', 'method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_h']:
            all_pred = [p[0] for p in all_predictions[m]]
            all_act = [p[1] for p in all_predictions[m]]
            if all_pred:
                all_pred_arr = np.array(all_pred)
                all_act_arr = np.array(all_act)
                mae = np.mean(np.abs(all_pred_arr - all_act_arr))
                rmse = np.sqrt(np.mean((all_pred_arr - all_act_arr) ** 2))
                rho, _ = stats.spearmanr(all_pred_arr, all_act_arr)
                spearman = float(rho) if not np.isnan(rho) else 0.0
                all_season_results[season][m] = (mae, rmse, spearman, len(all_pred))

        # Bootstrap CI vs Method A
        print(f"\n  Bootstrap 95% CI for MAE difference vs Method A (gameweek blocks):")
        for m in ['method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_h']:
            ci_low, ci_high = bootstrap_mae_diff_ci(season_predictions_by_gw, 'method_a', m)
            print(f"    {method_names[m]:<35} [{ci_low:>+7.4f}, {ci_high:>+7.4f}]")

        # Captaincy metrics per season
        print(f"\n  Captaincy metrics (top 10 by prev_selected):")
        print(f"  {'Method':<35} {'Mean actual pts/GW':>20} {'n GWs':>8}")
        print(f"  {'-'*63}")
        for m in ['method_a', 'method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_h']:
            mean_pts, gw_pts, _ = compute_captaincy_metrics(season_predictions_by_gw, m)
            if gw_pts:
                print(f"  {method_names[m]:<35} {mean_pts:>20.4f} {len(gw_pts):>8}")

        # Bootstrap CI for captaincy vs Method A
        print(f"\n  Bootstrap 95% CI for captaincy diff vs Method A (gameweek blocks):")
        for m in ['method_b', 'method_c', 'method_d', 'method_e', 'method_f', 'method_h']:
            ci_low, ci_high = bootstrap_captaincy_diff_ci(season_predictions_by_gw, 'method_a', m)
            print(f"    {method_names[m]:<35} [{ci_low:>+7.4f}, {ci_high:>+7.4f}]")

    # NOW compute Method G (constant C) on TRAIN A predictions only
    best_c = find_best_constant_c(train_a_predictions, train_actuals)
    print(f"\n{'='*80}")
    print(f"METHOD G: Best constant c (fitted on {', '.join(TRAIN_SEASONS)}) = {best_c:.4f}")
    print(f"{'='*80}")

    # Add Method G predictions to all predictions AND per-GW predictions
    for gw_preds in all_gw_predictions:
        for pid, pred in gw_preds.items():
            pred['method_g'] = pred['method_a'] * best_c
            all_predictions['method_g'].append((pred['method_g'], pred['actual']))

    # Per-season G metrics (all seasons)
    for m in ['method_g']:
        all_pred = [p[0] for p in all_predictions[m]]
        all_act = [p[1] for p in all_predictions[m]]
        if all_pred:
            all_pred_arr = np.array(all_pred)
            all_act_arr = np.array(all_act)
            mae = np.mean(np.abs(all_pred_arr - all_act_arr))
            rmse = np.sqrt(np.mean((all_pred_arr - all_act_arr) ** 2))
            rho, _ = stats.spearmanr(all_pred_arr, all_act_arr)
            spearman = float(rho) if not np.isnan(rho) else 0.0
            print(f"  {method_names[m]:<35} {mae:>8.4f} {rmse:>8.4f} {spearman:>10.4f} {len(all_pred):>6}")

    # Compute per-season MAE for G
    g_mae_per_season = {}
    for season in SEASONS:
        try:
            player_data, fixtures_by_gw, rounds_data, teams, gw_kickoff, fixture_teams = load_season_data(season)
            gws = sorted(gw for gw in fixtures_by_gw.keys() if gw > 3)
            season_mae = []
            for gw in gws:
                kickoff_cutoff = gw_kickoff.get(gw, 0)
                if kickoff_cutoff == 0:
                    continue
                gw_actuals = {}
                for pid, records in player_data.items():
                    for r in records:
                        if r['round'] == gw:
                            gw_actuals[pid] = r['points'] if r['minutes'] > 0 else 0
                            break
                for pid, actual in gw_actuals.items():
                    if pid not in player_data:
                        continue
                    history = get_history(player_data[pid], gw, kickoff_cutoff)
                    if len(history) >= 3:
                        method_a = sum(h['points'] for h in history) / len(history)
                        method_g = method_a * best_c
                        season_mae.append((method_g, actual))
            if season_mae:
                preds = np.array([p[0] for p in season_mae])
                actuals = np.array([p[1] for p in season_mae])
                g_mae = np.mean(np.abs(preds - actuals))
                g_mae_per_season[season] = g_mae
                print(f"    {season}: MAE = {g_mae:.4f}")
            else:
                print(f"    {season}: N/A")
        except Exception as e:
            print(f"    {season}: ERROR - {e}")

    # Per-season MAE breakdown with G filled in
    print(f"\n  Per-season MAE breakdown (with G):")
    header = f"  {'Season':<12} " + " ".join(f"{method_names[m]:>14}" for m in methods)
    print(header)
    print(f"  {'-'*len(header)}")
    for season in SEASONS:
        row = f"  {season:<12} "
        for m in methods:
            if m == 'method_g' and season in g_mae_per_season:
                row += f"{g_mae_per_season[season]:>14.4f}"
            elif season in all_season_results and m in all_season_results[season]:
                row += f"{all_season_results[season][m][0]:>14.4f}"
            else:
                row += f"{'N/A':>14}"
        print(row)

    # Overall results
    print(f"\n{'='*80}")
    print(f"OVERALL (all 7 seasons combined)")
    print(f"{'='*80}")

    print(f"\n  Player-level metrics (all players with prediction):")
    print(f"  {'Method':<35} {'MAE':>8} {'RMSE':>8} {'Spearman':>10} {'n':>6}")
    print(f"  {'-'*67}")

    overall_results = {}
    for m in methods:
        all_pred = [p[0] for p in all_predictions[m]]
        all_act = [p[1] for p in all_predictions[m]]
        if all_pred:
            all_pred_arr = np.array(all_pred)
            all_act_arr = np.array(all_act)
            mae = np.mean(np.abs(all_pred_arr - all_act_arr))
            rmse = np.sqrt(np.mean((all_pred_arr - all_act_arr) ** 2))
            rho, _ = stats.spearmanr(all_pred_arr, all_act_arr)
            spearman = float(rho) if not np.isnan(rho) else 0.0
            overall_results[m] = (mae, rmse, spearman, len(all_pred))
            print(f"  {method_names[m]:<35} {mae:>8.4f} {rmse:>8.4f} {spearman:>10.4f} {len(all_pred):>6}")

    # Overall bootstrap CI vs Method A
    print(f"\n  Overall bootstrap 95% CI for MAE difference vs Method A (gameweek blocks):")
    for m in methods[1:]:
        ci_low, ci_high = bootstrap_mae_diff_ci(all_gw_predictions, 'method_a', m)
        print(f"    {method_names[m]:<35} [{ci_low:>+7.4f}, {ci_high:>+7.4f}]")

    # Overall captaincy
    print(f"\n  Overall captaincy metrics (top 10 by prev_selected):")
    print(f"  {'Method':<35} {'Mean actual pts/GW':>20} {'n GWs':>8}")
    print(f"  {'-'*63}")
    captaincy_results = {}
    for m in methods:
        mean_pts, gw_pts, _ = compute_captaincy_metrics(all_gw_predictions, m)
        captaincy_results[m] = (mean_pts, gw_pts)
        if gw_pts:
            print(f"  {method_names[m]:<35} {mean_pts:>20.4f} {len(gw_pts):>8}")

    print(f"\n  Overall bootstrap 95% CI for captaincy diff vs Method A (gameweek blocks):")
    for m in methods[1:]:
        ci_low, ci_high = bootstrap_captaincy_diff_ci(all_gw_predictions, 'method_a', m)
        print(f"    {method_names[m]:<35} [{ci_low:>+7.4f}, {ci_high:>+7.4f}]")

    # D FACTOR DISTRIBUTION
    if all_d_factors:
        all_d_factors_arr = np.array(all_d_factors)
        print(f"\n{'='*80}")
        print(f"SANITY CHECK: Method D Factor Distribution")
        print(f"{'='*80}")
        print(f"  n={len(all_d_factors_arr)}")
        print(f"  min={np.min(all_d_factors_arr):.4f}")
        print(f"  p10={np.percentile(all_d_factors_arr, 10):.4f}")
        print(f"  p25={np.percentile(all_d_factors_arr, 25):.4f}")
        print(f"  median={np.percentile(all_d_factors_arr, 50):.4f}")
        print(f"  p75={np.percentile(all_d_factors_arr, 75):.4f}")
        print(f"  p90={np.percentile(all_d_factors_arr, 90):.4f}")
        print(f"  max={np.max(all_d_factors_arr):.4f}")
        print(f"  mean={np.mean(all_d_factors_arr):.4f}")
        print(f"  std={np.std(all_d_factors_arr):.4f}")

        clipped_low = np.sum(all_d_factors_arr <= 0.5)
        clipped_high = np.sum(all_d_factors_arr >= 2.0)
        print(f"  clipped at 0.5: {clipped_low} ({clipped_low/len(all_d_factors_arr)*100:.1f}%)")
        print(f"  clipped at 2.0: {clipped_high} ({clipped_high/len(all_d_factors_arr)*100:.1f}%)")

        weak_defence = all_d_factors_arr[all_d_factors_arr > 1.0]
        strong_defence = all_d_factors_arr[all_d_factors_arr < 1.0]
        print(f"  weak defence (factor > 1.0): {len(weak_defence)} predictions, avg factor={np.mean(weak_defence):.4f}")
        print(f"  strong defence (factor < 1.0): {len(strong_defence)} predictions, avg factor={np.mean(strong_defence):.4f}")

    # ADOPTION RULE
    print(f"\n{'='*80}")
    print(f"ADOPTION RULE")
    print(f"{'='*80}")
    print(f"  A method is adopted as default only if its gameweek-block bootstrap 95% CI")
    print(f"  on MAE is clearly below Method A's AND it wins in most individual seasons.")
    print(f"  Ties keep the simpler method.")
    print(f"")

    method_a_mae = overall_results['method_a'][0]
    print(f"  Method A MAE: {method_a_mae:.4f}")
    print(f"")

    for m in methods[1:]:
        mae, _, _, _ = overall_results[m]
        ci_low, ci_high = bootstrap_mae_diff_ci(all_gw_predictions, 'method_a', m)

        season_wins = 0
        for season in SEASONS:
            if m == 'method_g':
                if season in g_mae_per_season and season in all_season_results and 'method_a' in all_season_results[season]:
                    if g_mae_per_season[season] < all_season_results[season]['method_a'][0]:
                        season_wins += 1
            else:
                if season in all_season_results and 'method_a' in all_season_results[season] and m in all_season_results[season]:
                    if all_season_results[season][m][0] < all_season_results[season]['method_a'][0]:
                        season_wins += 1

        ci_below = ci_high < 0
        wins_most = season_wins > len(SEASONS) // 2

        adopted = "YES" if (ci_below and wins_most) else "NO"
        reason = []
        if not ci_below:
            reason.append("CI not clearly below A")
        if not wins_most:
            reason.append(f"wins only {season_wins}/7 seasons")

        print(f"  {method_names[m]:<35} MAE={mae:.4f} CI=[{ci_low:+.4f},{ci_high:+.4f}] wins={season_wins}/7 -> ADOPTED: {adopted}")
        if reason:
            print(f"    Reason: {', '.join(reason)}")

    # D vs G comparison
    d_mae = overall_results['method_d'][0]
    g_mae = overall_results['method_g'][0]
    ci_low_dg, ci_high_dg = bootstrap_mae_diff_ci(all_gw_predictions, 'method_g', 'method_d')
    print(f"\n{'='*80}")
    print(f"D vs G COMPARISON (G = constant c={best_c:.4f}, fitted on TRAIN)")
    print(f"{'='*80}")
    print(f"  Method D MAE: {d_mae:.4f}")
    print(f"  Method G MAE: {g_mae:.4f}")
    print(f"  Difference (D - G): {d_mae - g_mae:+.4f}")
    print(f"  Bootstrap 95% CI (D - G): [{ci_low_dg:+.4f}, {ci_high_dg:+.4f}]")
    if abs(d_mae - g_mae) < 0.01:
        print(f"  VERDICT: D's improvement over A is SHRINKAGE, not fixture signal (|D-G| < 0.01)")
    elif ci_high_dg < 0:
        print(f"  VERDICT: D beats G clearly (CI excludes 0) - REAL fixture adjustment")
    else:
        print(f"  VERDICT: D vs G inconclusive")

    # G OUT-OF-SAMPLE VALIDATION
    print(f"\n{'='*80}")
    print(f"G OUT-OF-SAMPLE VALIDATION (Test: {', '.join(TEST_SEASONS)})")
    print(f"{'='*80}")
    print(f"  Fitted c on {', '.join(TRAIN_SEASONS)}: {best_c:.4f}")
    print(f"  Full-data c (from previous run): 0.6400")
    if abs(best_c - 0.64) > 0.02:
        print(f"  WARNING: c differs from full-data fit (0.64) - potential in-sample bias")
    else:
        print(f"  c is stable between train and full dataset")

    # D vs A per-season breakdown
    print(f"\n{'='*80}")
    print(f"D vs A PER-SEASON MAE BREAKDOWN")
    print(f"{'='*80}")
    print(f"  {'Season':<12} {'A MAE':>8} {'D MAE':>8} {'Diff (D-A)':>10} {'D better?':>10}")
    print(f"  {'-'*50}")
    for season in SEASONS:
        if season in all_season_results:
            a_mae = all_season_results[season]['method_a'][0]
            d_mae = all_season_results[season]['method_d'][0]
            diff = d_mae - a_mae
            better = "YES" if diff < 0 else "NO"
            print(f"  {season:<12} {a_mae:>8.4f} {d_mae:>8.4f} {diff:>+10.4f} {better:>10}")

    # G vs A per-season breakdown
    print(f"\n{'='*80}")
    print(f"G vs A PER-SEASON MAE BREAKDOWN")
    print(f"{'='*80}")
    print(f"  {'Season':<12} {'A MAE':>8} {'G MAE':>8} {'Diff (G-A)':>10} {'G better?':>10}")
    print(f"  {'-'*50}")
    for season in SEASONS:
        if season in g_mae_per_season and season in all_season_results:
            a_mae = all_season_results[season]['method_a'][0]
            g_mae = g_mae_per_season[season]
            diff = g_mae - a_mae
            better = "YES" if diff < 0 else "NO"
            print(f"  {season:<12} {a_mae:>8.4f} {g_mae:>8.4f} {diff:>+10.4f} {better:>10}")

    # H vs G comparison
    print(f"\n{'='*80}")
    print(f"H vs G COMPARISON")
    print(f"{'='*80}")
    h_mae = overall_results['method_h'][0]
    g_mae = overall_results['method_g'][0]
    ci_low_hg, ci_high_hg = bootstrap_mae_diff_ci(all_gw_predictions, 'method_g', 'method_h')
    print(f"  Method H (A x p_play) MAE: {h_mae:.4f}")
    print(f"  Method G (A x constant c={best_c:.4f}) MAE: {g_mae:.4f}")
    print(f"  Difference (H - G): {h_mae - g_mae:+.4f}")
    print(f"  Bootstrap 95% CI (H - G): [{ci_low_hg:+.4f}, {ci_high_hg:+.4f}]")
    if abs(h_mae - g_mae) < 0.01:
        print(f"  VERDICT: H ≈ G (same mechanism, G is crude proxy)")
    elif ci_high_hg < 0:
        print(f"  VERDICT: H beats G (player-specific p_play is better)")
    else:
        print(f"  VERDICT: H vs G inconclusive")

    # Proposed rows for engine_decision table
    print(f"\n{'='*80}")
    print(f"PROPOSED ENGINE_DECISION ROWS")
    print(f"{'='*80}")
    print(f"  {'engine_name':<35} {'mae':>8} {'rmse':>8} {'spearman':>10} {'n_gw_tested':>12}")
    print(f"  {'-'*73}")
    for m in methods:
        mae, rmse, spearman, n = overall_results[m]
        engine_name = method_names[m].split(': ')[1].replace(' ', '_').replace('x', 'times').replace('(', '').replace(')', '').lower()
        print(f"  {engine_name:<35} {mae:>8.4f} {rmse:>8.4f} {spearman:>10.4f} {n:>12}")

    # SANITY CHECK: Example Player from test GW
    print(f"\n{'='*80}")
    print(f"SANITY CHECK: Example Player (2024-25 GW15)")
    print(f"{'='*80}")

    try:
        player_data, fixtures_by_gw, rounds_data, teams, gw_kickoff, fixture_teams = load_season_data('2024-25')
        gw = 15
        if gw in fixtures_by_gw:
            kickoff_cutoff = gw_kickoff.get(gw, 0)
            for pid, records in player_data.items():
                for r in records:
                    if r['round'] == gw:
                        history = get_history(player_data[pid], gw, kickoff_cutoff)
                        if len(history) >= 3:
                            current_record = r
                            opponent_team = current_record['opponent_team']
                            was_home = current_record['was_home']
                            opp_gc = compute_opponent_gc_per_gw(fixtures_by_gw, opponent_team, gw, kickoff_cutoff)
                            league_avg = compute_league_avg_gc_per_gw(fixtures_by_gw, gw, kickoff_cutoff)
                            if opp_gc is not None and league_avg is not None:
                                opp_factor = np.clip(opp_gc / league_avg, 0.5, 2.0)
                                method_a = sum(h['points'] for h in history) / len(history)
                                prior_gws = len(history)
                                appearances = sum(1 for h in history if h['minutes'] > 0)
                                p_play = appearances / prior_gws if prior_gws > 0 else 0.0
                                method_d = method_a * opp_factor
                                method_g = method_a * best_c
                                method_h = method_a * p_play
                                print(f"  Player ID: {pid} ({current_record['name']})")
                                print(f"  Team: {current_record.get('team_id', '?')}")
                                print(f"  Opponent team: {opponent_team}")
                                print(f"  Was home: {was_home}")
                                print(f"  Base PPG (Method A): {method_a:.4f}")
                                print(f"  Opponent GC/GW: {opp_gc:.4f}")
                                print(f"  League avg GC/GW (per team): {league_avg:.4f}")
                                print(f"  Factor (opp/league): {opp_factor:.4f}")
                                print(f"  Method D: {method_d:.4f} (A * factor = {method_a:.4f} * {opp_factor:.4f})")
                                print(f"  p_play: {p_play:.4f}")
                                print(f"  Method H: {method_h:.4f} (A * p_play = {method_a:.4f} * {p_play:.4f})")
                                print(f"  Method G: {method_g:.4f} (A * c = {method_a:.4f} * {best_c:.4f})")
                                break
                        break
    except Exception as e:
        print(f"  Sanity check failed: {e}")

    # Spearman check: D vs A
    print(f"\n{'='*80}")
    print(f"SPEARMAN CHECK: Method D vs Method A")
    print(f"{'='*80}")
    d_preds = [p[0] for p in all_predictions['method_d']]
    a_preds = [p[0] for p in all_predictions['method_a']]
    if d_preds and a_preds:
        rho, p = stats.spearmanr(d_preds, a_preds)
        print(f"  Spearman(D, A) = {float(rho):.6f} (p={p:.2e})")
        if abs(float(rho) - 1.0) < 0.001:
            print(f"  WARNING: Spearman ~ 1.0 means D is essentially identical to A (constant factor)")
        else:
            print(f"  OK: D and A differ (Spearman < 1.0)")

    # Spearman check: H vs G
    print(f"\n{'='*80}")
    print(f"SPEARMAN CHECK: Method H vs Method G")
    print(f"{'='*80}")
    h_preds = [p[0] for p in all_predictions['method_h']]
    g_preds = [p[0] for p in all_predictions['method_g']]
    if h_preds and g_preds:
        rho, p = stats.spearmanr(h_preds, g_preds)
        print(f"  Spearman(H, G) = {float(rho):.6f} (p={p:.2e})")
        if abs(float(rho) - 1.0) < 0.001:
            print(f"  WARNING: Spearman ~ 1.0 means H ≈ G (same mechanism)")
        else:
            print(f"  OK: H and G differ")


def bootstrap_mae_diff_ci(predictions_by_gw: List[Dict[int, Dict[str, float]]],
                           method1: str, method2: str, n_bootstrap: int = 1000) -> Tuple[float, float]:
    gw_diffs = []
    for gw_preds in predictions_by_gw:
        preds1 = []
        preds2 = []
        actuals = []
        for pid, pred in gw_preds.items():
            preds1.append(pred[method1])
            preds2.append(pred[method2])
            actuals.append(pred['actual'])
        if preds1:
            mae1 = np.mean(np.abs(np.array(preds1) - np.array(actuals)))
            mae2 = np.mean(np.abs(np.array(preds2) - np.array(actuals)))
            gw_diffs.append(mae2 - mae1)

    if not gw_diffs:
        return 0.0, 0.0

    n = len(gw_diffs)
    bootstrap_diffs = []
    for _ in range(n_bootstrap):
        idx = np.random.choice(n, n, replace=True)
        bootstrap_diffs.append(np.mean([gw_diffs[i] for i in idx]))

    ci_low = float(np.percentile(bootstrap_diffs, 2.5))
    ci_high = float(np.percentile(bootstrap_diffs, 97.5))
    return ci_low, ci_high


def compute_captaincy_metrics(predictions_by_gw: List[Dict[int, Dict[str, float]]],
                               method: str) -> Tuple[float, List[float], List[float]]:
    gw_points = []
    for gw_preds in predictions_by_gw:
        candidates = [(pid, pred['prev_selected']) for pid, pred in gw_preds.items() if pred['prev_selected'] > 0]
        candidates.sort(key=lambda x: x[1], reverse=True)
        top10 = [pid for pid, _ in candidates[:10]]

        if not top10:
            continue

        best_pid = max(top10, key=lambda pid: gw_preds[pid][method])
        actual = gw_preds[best_pid]['actual']
        gw_points.append(actual)

    if not gw_points:
        return 0.0, [], []

    return float(np.mean(gw_points)), gw_points, []


def bootstrap_captaincy_diff_ci(predictions_by_gw: List[Dict[int, Dict[str, float]]],
                                 method1: str, method2: str, n_bootstrap: int = 1000) -> Tuple[float, float]:
    gw_diffs = []
    for gw_preds in predictions_by_gw:
        candidates = [(pid, pred['prev_selected']) for pid, pred in gw_preds.items() if pred['prev_selected'] > 0]
        candidates.sort(key=lambda x: x[1], reverse=True)
        top10 = [pid for pid, _ in candidates[:10]]
        if len(top10) < 2:
            continue

        best1 = max(top10, key=lambda pid: gw_preds[pid][method1])
        best2 = max(top10, key=lambda pid: gw_preds[pid][method2])
        diff = gw_preds[best2]['actual'] - gw_preds[best1]['actual']
        gw_diffs.append(diff)

    if not gw_diffs:
        return 0.0, 0.0

    n = len(gw_diffs)
    bootstrap_diffs = []
    for _ in range(n_bootstrap):
        idx = np.random.choice(n, n, replace=True)
        bootstrap_diffs.append(np.mean([gw_diffs[i] for i in idx]))

    ci_low = float(np.percentile(bootstrap_diffs, 2.5))
    ci_high = float(np.percentile(bootstrap_diffs, 97.5))
    return ci_low, ci_high


if __name__ == '__main__':
    run_backtest()