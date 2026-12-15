"""Sanity check: derived lambdas vs market probabilities on sample fixtures."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from fpl_advisor.domain.odds_model import (
    derive_lambdas, strip_overround_3way, strip_overround_2way, _poisson_pmf
)

conn = sqlite3.connect("data/fpl.db")
conn.row_factory = sqlite3.Row

# Pick 10 fixtures spread across GW1-15
rows = conn.execute("""
    SELECT fo.fixture_id, fo.gameweek, fo.home_team_id, fo.away_team_id,
           fo.home_win_odds, fo.draw_odds, fo.away_win_odds,
           fo.over_2_5_odds, fo.under_2_5_odds
    FROM fixture_odds fo
    WHERE fo.gameweek IN (1, 2, 3, 5, 7, 9, 10, 12, 14, 15)
    ORDER BY fo.gameweek, fo.fixture_id
    LIMIT 10
""").fetchall()

print(f"{'GW':<4}{'Fixture':<28}{'lh':<6}{'la':<6}{'P(H)mkt':<9}{'P(H)mdl':<9}{'|dH|':<7}{'P(ov)mkt':<10}{'P(ov)mdl':<10}{'|dOv|'}")
worst_h = 0.0
worst_ov = 0.0
for r in rows:
    lh, la = derive_lambdas(
        r["home_win_odds"], r["draw_odds"], r["away_win_odds"],
        r["over_2_5_odds"], r["under_2_5_odds"],
    )
    p_h_mkt, p_d_mkt, _ = strip_overround_3way(
        r["home_win_odds"], r["draw_odds"], r["away_win_odds"]
    )
    p_over_mkt = strip_overround_2way(r["over_2_5_odds"], r["under_2_5_odds"])
    p_h_mdl = sum(
        _poisson_pmf(h, lh) * _poisson_pmf(a, la)
        for h in range(11) for a in range(11) if h > a
    )
    p_over_mdl = sum(
        _poisson_pmf(h, lh) * _poisson_pmf(a, la)
        for h in range(11) for a in range(11) if h + a > 2
    )
    home = conn.execute(
        "SELECT short_name FROM teams WHERE team_id=?", (r["home_team_id"],)
    ).fetchone()[0]
    away = conn.execute(
        "SELECT short_name FROM teams WHERE team_id=?", (r["away_team_id"],)
    ).fetchone()[0]
    d_h = abs(p_h_mdl - p_h_mkt)
    d_ov = abs(p_over_mdl - p_over_mkt)
    worst_h = max(worst_h, d_h)
    worst_ov = max(worst_ov, d_ov)
    print(
        f"{r['gameweek']:<4}{f'{home} vs {away}':<28}{lh:<6.2f}{la:<6.2f}"
        f"{p_h_mkt:<9.3f}{p_h_mdl:<9.3f}{d_h:<7.3f}"
        f"{p_over_mkt:<10.3f}{p_over_mdl:<10.3f}{d_ov:.3f}"
    )

print(f"\nWorst |P(H) model - market|: {worst_h:.3f}")
print(f"Worst |P(over) model - market|: {worst_ov:.3f}")

# Lambda distribution over all 150 fixtures
print("\n--- lambda distribution (all 150 fixtures) ---")
lambdas_h = []
lambdas_a = []
for r in conn.execute("SELECT * FROM fixture_odds"):
    lh, la = derive_lambdas(
        r["home_win_odds"], r["draw_odds"], r["away_win_odds"],
        r["over_2_5_odds"], r["under_2_5_odds"],
    )
    lambdas_h.append(lh)
    lambdas_a.append(la)

print(f"lambda_home: min={min(lambdas_h):.2f} max={max(lambdas_h):.2f} mean={sum(lambdas_h)/len(lambdas_h):.3f}")
print(f"lambda_away: min={min(lambdas_a):.2f} max={max(lambdas_a):.2f} mean={sum(lambdas_a)/len(lambdas_a):.3f}")
print(f"lambda_total mean: {(sum(lambdas_h)+sum(lambdas_a))/len(lambdas_h):.3f} (league_avg reference: 1.375 per team)")
