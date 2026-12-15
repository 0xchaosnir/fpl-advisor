"""Bookmaker odds models for fixture-aware player rating adjustment.

Uses Poisson regression with bookmaker odds to derive expected goals (lambda)
for each team in a fixture, enabling fixture-adjusted player ratings.
"""

from math import exp, factorial
from typing import Tuple, Optional

MAX_GOALS = 10


def _poisson_pmf(k: int, lam: float) -> float:
    """P(X=k) for X ~ Poisson(lam)."""
    return exp(-lam) * lam**k / factorial(k)


def strip_overround_3way(
    home: float, draw: float, away: float
) -> Tuple[float, float, float]:
    """Strip bookmaker margin from 1X2 decimal odds.

    Returns fair probabilities summing to 1.0.
    Uses inverse odds normalization: sum(1/odds) = 1, then divide each
    by the sum to get normalized probabilities.
    """
    inv = [1.0 / home, 1.0 / draw, 1.0 / away]
    total = sum(inv)
    if total == 0:
        return (0.333333, 0.333333, 0.333333)
    return (inv[0] / total, inv[1] / total, inv[2] / total)


def strip_overround_2way(over: float, under: float) -> float:
    """Strip overround from over/under 2.5 goals decimal odds.

    Returns fair P(over 2.5 goals).
    """
    inv_o = 1.0 / over
    inv_u = 1.0 / under
    total = inv_o + inv_u
    if total == 0:
        return 0.5
    return inv_o / total


def derive_lambdas(
    home_odds: float,
    draw_odds: float,
    away_odds: float,
    over_2_5_odds: Optional[float] = None,
    under_2_5_odds: Optional[float] = None,
    max_goals: int = MAX_GOALS,
) -> Tuple[float, float]:
    """Fit (lambda_home, lambda_away) so Poisson outcomes match market probabilities.

    Grid search over [0.2, 4.0] step 0.05 minimizes squared error against market
    probabilities. If over/under odds provided, fits to both 1X2 and over/under.
    Otherwise fits only to 1X2 probabilities.

    Returns (lambda_home, lambda_away) - expected goals for each team.
    """
    p_home, p_draw, p_away = strip_overround_3way(home_odds, draw_odds, away_odds)

    if over_2_5_odds is not None and under_2_5_odds is not None:
        p_over = strip_overround_2way(over_2_5_odds, under_2_5_odds)
        use_over = True
    else:
        p_over = 0.0
        use_over = False

    best_loss = float("inf")
    best_lh, best_la = 1.35, 1.35  # league average default

    # Grid search: [0.2, 4.0] step 0.05 = 4 to 80 inclusive
    for lh_step in range(4, 81):
        lh = lh_step * 0.05
        pmf_h = [_poisson_pmf(k, lh) for k in range(max_goals + 1)]
        for la_step in range(4, 81):
            la = la_step * 0.05
            pmf_a = [_poisson_pmf(k, la) for k in range(max_goals + 1)]

            p_h = 0.0
            p_d = 0.0
            p_over_calc = 0.0
            for h in range(max_goals + 1):
                for a in range(max_goals + 1):
                    joint = pmf_h[h] * pmf_a[a]
                    if h > a:
                        p_h += joint
                    elif h == a:
                        p_d += joint
                    if h + a > 2:
                        p_over_calc += joint

            loss = (p_h - p_home) ** 2 + (p_d - p_draw) ** 2
            if use_over:
                loss += (p_over_calc - p_over) ** 2

            if loss < best_loss:
                best_loss = loss
                best_lh, best_la = lh, la

    return (best_lh, best_la)