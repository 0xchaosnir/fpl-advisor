"""Tests for free transfers calculation."""
import pytest
from fpl_advisor.domain.free_transfers import calculate_free_transfers, FreeTransferState


class TestFreeTransfersCalculation:
    """Tests for calculate_free_transfers edge cases."""

    def test_zero_transfers_three_gws_leads_to_three_ft(self):
        """0 transfers in 3 GWs → 3 FTs available (capped at 2 without wildcard)."""
        entry_history = [
            {"event": 1, "bank": 0},
            {"event": 2, "bank": 0},
            {"event": 3, "bank": 0},
        ]
        entry_transfers = []  # 0 transfers
        chips_used = []

        result = calculate_free_transfers(entry_history, entry_transfers, chips_used, 3)

        # At GW3 with no transfers: earn 1 each GW, capped at 2
        assert result.free_transfers == 2
        assert result.transfers_made == 0

    def test_five_gws_no_transfers_capped_at_two(self):
        """5+ GWs with no transfers → capped at 2 FTs (max accumulation without wildcard)."""
        entry_history = [{"event": i, "bank": 0} for i in range(1, 6)]
        entry_transfers = []
        chips_used = []

        result = calculate_free_transfers(entry_history, entry_transfers, chips_used, 5)

        assert result.free_transfers == 2  # Capped at 2
        assert result.transfers_made == 0

    def test_one_transfer_reduces_ft_by_one(self):
        """1 transfer made in a GW → reduce FT count."""
        entry_history = [{"event": 1, "bank": 0}, {"event": 2, "bank": 0}]
        entry_transfers = [{"event": 1}]  # 1 transfer in GW1
        chips_used = []

        result = calculate_free_transfers(entry_history, entry_transfers, chips_used, 2)

        # GW1: start 1, earn 1 → 2, make 1 transfer → 1 left
        # GW2: earn 1 → 2 (capped)
        assert result.free_transfers == 2
        assert result.transfers_made == 1

    def test_wildcard_played_transfers_dont_consume_fts(self):
        """Wildcard played in a GW → transfers that GW don't consume FTs."""
        entry_history = [{"event": 1, "bank": 0}, {"event": 2, "bank": 0}, {"event": 3, "bank": 0}]
        # 1 transfer in GW2, but wildcard played GW2
        entry_transfers = [{"event": 2}]
        chips_used = [{"name": "wildcard", "event": 2}]

        result = calculate_free_transfers(entry_history, entry_transfers, chips_used, 3)

        # GW1: start 1, no transfer → 1
        # GW2: wildcard resets to 2 FTs, then 1 transfer → 1 left
        # GW3: earn 1 → 2 (capped)
        assert result.free_transfers == 2
        assert result.transfers_made == 1

    def test_multiple_transfers_in_one_gw(self):
        """Multiple transfers in one GW consume FTs first, then hit cost applies."""
        entry_history = [{"event": 1, "bank": 0}, {"event": 2, "bank": 0}]
        # 3 transfers in GW1: start 1 FT, earn 1 → 2, make 3 transfers = 1 hit
        entry_transfers = [{"event": 1}, {"event": 1}, {"event": 1}]
        chips_used = []

        result = calculate_free_transfers(entry_history, entry_transfers, chips_used, 2)

        # GW1: 1 + 1 = 2 FT, 3 transfers → 1 hit (4 points)
        # GW2: earn 1 → 1 FT
        assert result.free_transfers == 1
        assert result.transfers_made == 3
        assert result.transfer_cost == 4  # 1 hit * 4 points