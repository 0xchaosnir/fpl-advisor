"""Validation runner - coordinates all validators."""
from dataclasses import dataclass
from typing import Dict, List, Optional

from fpl_advisor.data.db import Database
from fpl_advisor.data.raw_store import RawStore
from fpl_advisor.errors import StaleDataError, ValidationError
from fpl_advisor.logging import get_logger
from fpl_advisor.validate.freshness import FreshnessValidator
from fpl_advisor.validate.invariants import InvariantValidator
from fpl_advisor.validate.reconcile import Reconciler

logger = get_logger(__name__)


@dataclass
class ValidationResult:
    """Result of all validations."""
    freshness_ages: Dict[str, float]
    freshness_warnings: List[str]
    fixture_warnings: List[str]
    squad_warnings: List[str]
    reconciliation: Optional[object] = None  # ReconciliationResult
    passed: bool = True


class ValidationRunner:
    """Run all validations for a gameweek."""

    def __init__(self, db: Database, raw_store: Optional[RawStore] = None):
        self.db = db
        self.raw_store = raw_store or RawStore()
        self.freshness_validator = FreshnessValidator(self.raw_store)
        self.invariant_validator = InvariantValidator(self.db)
        self.reconciler = Reconciler(self.db)

    def run_for_gameweek(
        self,
        gameweek: int,
        allow_stale: bool = False,
        require_reconciliation: bool = True,
    ) -> ValidationResult:
        """Run all validations for a gameweek."""
        result = ValidationResult(
            freshness_ages={},
            freshness_warnings=[],
            fixture_warnings=[],
            squad_warnings=[],
        )

        # 1. Freshness check
        freshness = self.freshness_validator.check_all_for_gw(gameweek, allow_stale)
        result.freshness_ages = freshness["ages"]
        result.freshness_warnings = freshness["warnings"]

        # 2. Fixture invariants
        result.fixture_warnings = self.invariant_validator.validate_fixtures()

        # 3. Squad validation (only if picks exist for this GW)
        picks = self.db.get_my_picks(gameweek)
        if picks:
            result.squad_warnings = self.invariant_validator.validate_squad(gameweek)

            # 4. Score reconciliation (for finished GWs with picks)
            if require_reconciliation:
                try:
                    result.reconciliation = self.reconciler.reconcile_gameweek(gameweek)
                except Exception as e:
                    logger.error("Reconciliation failed", gameweek=gameweek, error=str(e))
                    result.passed = False
                    raise
        else:
            # No picks for this GW - skip squad validation and reconciliation
            result.squad_warnings = ["No picks found for GW {gameweek} - skipping squad validation".format(gameweek=gameweek)]

        result.passed = True
        return result

    def run_idle_checks(self) -> Dict[str, float]:
        """Run freshness checks with idle limits."""
        return self.freshness_validator.check_idle_freshness()