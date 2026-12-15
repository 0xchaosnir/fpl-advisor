"""Fit beta for OddsAdjustedEngine and report MAE by beta.

Run: python scripts/calibrate_beta.py
Uses scipy for fast lambda derivation.
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson


def derive_lambdas_scipy(home_odds, draw_odds, away_odds, over_2_5=None, under_2_5=None):
    """Fast lambda derivation using scipy optimization."""
    def objective(x):
        lh, la = x
        if lh <= 0 or la <= 0:
            return 1e10

        # Compute probabilities from Poisson
        h_probs = poisson.pmf(np.arange(10), lh)
        a_probs = poisson.pmf(np.arange(10), la)

        p_h = sum(h_probs[h] * (1 - a_probs[:h+1].sum()) for h in range(10))
        p_d = sum(h_probs[k] * a_probs[k] for k in range(10))

        # Target probabilities from odds
        p_h_mkt = (1/home_odds) / (1/home_odds + 1/draw_odds + 1/away_odds)
        p_d_mkt = (1/draw_odds) / (1/home_odds + 1/draw_odds + 1/away_odds)

        loss = (p_h - p_h_mkt)**2 + (p_d - p_d_mkt)**2

        if over_2_5 and under_2_5:
            p_o_mkt = (1/over_2_5) / (1/over_2_5 + 1/under_2_5)
            p_o = sum(h_probs[h] * a_probs[a] for h in range(10) for a in range(10) if h + a > 2)
            loss += (p_o - p_o_mkt)**2

        return loss

    result = minimize(objective, [1.5, 1.5], method='L-BFGS-B',
                      bounds=[(0.1, 5.0), (0.1, 5.0)])
    return result.x[0], result.x[1]


def main():
    conn = sqlite3.connect("data/fpl.db")
    conn.row_factory = sqlite3.Row

    # Build scoring set
    scoring = conn.execute("""
        SELECT pg.player_id, pg.gameweek, pg.points as actual,
               p.points_per_game as ppg, p.team_id,
               f.fixture_id, f.home_team_id
        FROM player_gw pg
        JOIN players p ON pg.player_id = p.player_id
        JOIN fixtures f ON pg.fixture_id = f.fixture_id
        WHERE pg.gameweek BETWEEN 1 AND 14
          AND pg.points IS NOT NULL
          AND p.points_per_game > 0
    """).fetchall()

    # Get fixture_odds for each fixture
    odds_map = {}
    for row in conn.execute("SELECT * FROM fixture_odds"):
        odds_map[row["fixture_id"]] = dict(row)

    # Build rows with their pre-computed lambdas
    rows = []
    for s in scoring:
        odds = odds_map.get(s["fixture_id"])
        if odds is None:
            continue
        if not all(odds.get(k) for k in ["home_win_odds", "draw_odds", "away_win_odds"]):
            continue

        lh, la = derive_lambdas_scipy(
            odds["home_win_odds"], odds["draw_odds"], odds["away_win_odds"],
            odds.get("over_2_5_odds"), odds.get("under_2_5_odds"),
        )

        is_home = (s["team_id"] == s["fixture_home"])

        rows.append({
            "player_id": s["player_id"],
            "gw": s["gameweek"],
            "actual": s["actual"],
            "ppg": s["ppg"],
            "team_id": s["team_id"],
            "lh": lh,
            "la": la,
            "is_home": is_home,
            "fixture_id": s["fixture_id"],
        })

    # Split into train (GW1-10) and test (GW11-14)
    train_rows = [r for r in rows if r["gw"] <= 10]
    test_rows = [r for r in rows if r["gw"] >= 11]

    # Compute training-only league_avg
    lambdas = []
    for r in train_rows:
        lambdas.append(r["lh"])
        lambdas.append(r["la"])

    training_league_avg = sum(lambdas) / len(lambdas) if lambdas else 1.465

    print(f"Scoring set: {len(rows)} rows (train={len(train_rows)}, test={len(test_rows)})")
    print(f"Training-only league_avg: {training_league_avg:.4f}")
    print()
    print("| beta | Train MAE | Test MAE |")
    print("|------|-----------|----------|")

    results = {}
    for beta in [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]:
        train_errs = []
        for r in train_rows:
            lam = r["lh"] if r["is_home"] else r["la"]
            factor = (lam / training_league_avg) ** beta
            pred = r["ppg"] * factor
            train_errs.append(abs(pred - r["actual"]))
        train_mae = sum(train_errs) / len(train_errs) if train_errs else 0

        test_errs = []
        for r in test_rows:
            lam = r["lh"] if r["is_home"] else r["la"]
            factor = (lam / training_league_avg) ** beta
            pred = r["ppg"] * factor
            test_errs.append(abs(pred - r["actual"]))
        test_mae = sum(test_errs) / len(test_errs) if test_errs else 0

        results[beta] = {"train_mae": train_mae, "test_mae": test_mae}
        print(f"| {beta:.1f} | {train_mae:.4f} | {test_mae:.4f} |")

    # Summary
    best_beta = min(results.keys(), key=lambda b: results[b]["train_mae"])
    baseline_test_mae = results[0.0]["test_mae"]
    best_test_mae = results[best_beta]["test_mae"]
    delta = best_test_mae - baseline_test_mae

    print()
    print("=== Summary ===")
    print(f"Best beta (min train MAE): {best_beta}")
    print(f"Test MAE at beta={best_beta}: {best_test_mae:.4f}")
    print(f"Test MAE at baseline (beta=0): {baseline_test_mae:.4f}")
    print(f"Delta: {delta:.4f}")

    if delta < -0.02:
        print("Result: Meaningful improvement")
    elif delta > 0.01:
        print("Result: Worse than baseline")
    else:
        print("Result: No meaningful difference (noise)")


if __name__ == "__main__":
    main()