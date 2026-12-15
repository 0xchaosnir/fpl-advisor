"""Tests for odds_model.py - bookmaker odds to lambda derivation."""

import pytest
from fpl_advisor.domain.odds_model import (
    strip_overround_3way,
    strip_overround_2way,
    derive_lambdas,
    _poisson_pmf,
)


class TestStripOverround:
    """Tests for overround stripping functions."""

    def test_strip_overround_3way_sums_to_one(self):
        """Fair probabilities must sum to exactly 1.0."""
        # Test with various odds
        p1 = strip_overround_3way(2.0, 3.0, 4.0)
        assert abs(sum(p1) - 1.0) < 1e-10, f"Sum {sum(p1)} != 1.0"

        p2 = strip_overround_3way(1.5, 4.0, 5.0)
        assert abs(sum(p2) - 1.0) < 1e-10, f"Sum {sum(p2)} != 1.0"

        # Edge case: equal odds
        p3 = strip_overround_3way(2.0, 2.0, 2.0)
        assert abs(sum(p3) - 1.0) < 1e-10, f"Sum {sum(p3)} != 1.0"
        assert abs(p3[0] - 1/3) < 1e-10, "Equal odds should give equal probs"

    def test_strip_overround_2way_matches_bookmaker_margin(self):
        """2-way market should return probability that reflects margin."""
        # Even odds (no margin) -> 0.5
        p1 = strip_overround_2way(2.0, 2.0)
        assert abs(p1 - 0.5) < 1e-10, f"Even odds gave {p1}, expected 0.5"

        # Overpriced favorite (lower probability needed to balance margin)
        # Odds 1.5 vs 3.0: 1/1.5 = 0.667, 1/3.0 = 0.333, sum = 1.0
        # Fair probability = 0.667/1.0 = 0.667
        p2 = strip_overround_2way(1.5, 3.0)
        expected = (1/1.5) / (1/1.5 + 1/3.0)
        assert abs(p2 - expected) < 1e-10, f"Got {p2}, expected {expected}"

        # Typical over/under with margin
        p3 = strip_overround_2way(1.85, 1.95)
        # Should be between 0.45 and 0.55 (market has overround)
        assert 0.45 < p3 < 0.55, f"Reasonable over/under prob should be ~0.5, got {p3}"


def _calc_probs(lh: float, la: float, max_g: int = 10):
    """Calculate 1X2 and over/under probs from lambdas using independent Poisson."""
    p_h, p_d, p_o = 0.0, 0.0, 0.0
    for h in range(max_g + 1):
        for a in range(max_g + 1):
            joint = _poisson_pmf(h, lh) * _poisson_pmf(a, la)
            if h > a:
                p_h += joint
            elif h == a:
                p_d += joint
            if h + a > 2:
                p_o += joint
    p_a = 1.0 - p_h - p_d
    return p_h, p_d, p_a, p_o


class TestDeriveLambdas:
    """Tests for lambda derivation from odds."""

    def test_derive_lambdas_roundtrip(self):
        """Recover synthetic lambdas within ±0.15 tolerance (1X2-only and 1X2+OU paths)."""
        cases = [(1.5, 1.0), (1.8, 0.8), (1.2, 1.8), (0.9, 0.9)]
        overround = 1.05

        for true_lh, true_la in cases:
            p_h, p_d, p_a, p_over = _calc_probs(true_lh, true_la)

            # 1X2-only path
            h_odds = 1.0 / (p_h * overround)
            d_odds = 1.0 / (p_d * overround)
            a_odds = 1.0 / (p_a * overround)

            rec_lh, rec_la = derive_lambdas(h_odds, d_odds, a_odds, None, None)

            assert abs(rec_lh - true_lh) < 0.15, (
                f"1X2: λ_home {rec_lh} vs {true_lh} (case {true_lh},{true_la})"
            )
            assert abs(rec_la - true_la) < 0.15, (
                f"1X2: λ_away {rec_la} vs {true_la} (case {true_lh},{true_la})"
            )

            # 1X2 + over/under path
            o_odds = 1.0 / (p_over * overround)
            u_odds = 1.0 / ((1 - p_over) * overround)

            rec_lh2, rec_la2 = derive_lambdas(h_odds, d_odds, a_odds, o_odds, u_odds)

            assert abs(rec_lh2 - true_lh) < 0.15, (
                f"1X2+OU: λ_home {rec_lh2} vs {true_lh} (case {true_lh},{true_la})"
            )
            assert abs(rec_la2 - true_la) < 0.15, (
                f"1X2+OU: λ_away {rec_la2} vs {true_la} (case {true_lh},{true_la})"
            )

    def test_derive_lambdas_real_fixture(self):
        """Man City vs Bournemouth — verify λ reproduces market probabilities."""
        h_odds, d_odds, a_odds = 1.45, 4.50, 7.00
        o_odds, u_odds = 1.85, 1.95

        lh, la = derive_lambdas(h_odds, d_odds, a_odds, o_odds, u_odds)

        # Independent check: compute market probabilities from stripped odds
        p_h_mkt, p_d_mkt, _ = strip_overround_3way(h_odds, d_odds, a_odds)

        # Compute model probabilities from recovered λ
        p_h_model = sum(
            _poisson_pmf(h, lh) * _poisson_pmf(a, la)
            for h in range(11) for a in range(11) if h > a
        )
        p_d_model = sum(
            _poisson_pmf(k, lh) * _poisson_pmf(k, la) for k in range(11)
        )

        assert abs(p_h_model - p_h_mkt) < 0.05, (
            f"P(home) model {p_h_model:.3f} vs market {p_h_mkt:.3f}"
        )
        assert abs(p_d_model - p_d_mkt) < 0.05, (
            f"P(draw) model {p_d_model:.3f} vs market {p_d_mkt:.3f}"
        )
        assert lh > 1.0, "Strong home favorite should have λ_home > 1.0"
        assert la < 1.0, "Underdog should have λ_away < 1.0"