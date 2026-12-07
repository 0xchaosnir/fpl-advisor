"""Custom exceptions for FPL Advisor."""

from typing import Optional


class FplAdvisorError(Exception):
    """Base exception for FPL Advisor."""

    pass


class ConfigurationError(FplAdvisorError):
    """Raised when configuration is invalid or missing."""

    pass


class ValidationError(FplAdvisorError):
    """Raised when data validation fails."""

    pass


class ReconciliationError(FplAdvisorError):
    """Raised when score reconciliation fails."""

    def __init__(self, message: str, computed: int, official: int, details: Optional[dict] = None):
        super().__init__(message)
        self.computed = computed
        self.official = official
        self.details = details or {}


class StaleDataError(FplAdvisorError):
    """Raised when data exceeds freshness limits."""

    def __init__(
        self,
        message: str,
        source: str,
        age_hours: float,
        limit_hours: float,
    ):
        super().__init__(message)
        self.source = source
        self.age_hours = age_hours
        self.limit_hours = limit_hours


class UnknownSeasonError(FplAdvisorError):
    """Raised when season cannot be determined or has no ruleset."""

    pass


class ApiError(FplAdvisorError):
    """Raised when FPL API request fails."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        endpoint: Optional[str] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint


class GameweekError(FplAdvisorError):
    """Raised when gameweek operations fail."""

    pass


class SquadError(FplAdvisorError):
    """Raised when squad validation fails."""

    pass


class FixtureError(FplAdvisorError):
    """Raised when fixture validation fails."""

    pass