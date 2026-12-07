"""Data freshness validation."""
from typing import Dict, Optional

from fpl_advisor.config import get_settings
from fpl_advisor.data.raw_store import RawStore
from fpl_advisor.errors import StaleDataError
from fpl_advisor.logging import get_logger
from fpl_advisor.paths import get_paths

logger = get_logger(__name__)


class FreshnessValidator:
    """Validate data freshness against configured limits."""

    ENDPOINT_MAP = {
        "bootstrap": "bootstrap-static",
        "fixtures": "fixtures",
        "live": "event_{gw}_live",
        "element_summary": "element_summary_{player_id}",
        "entry": "entry_{team_id}",
        "entry_history": "entry_{team_id}_history",
        "entry_transfers": "entry_{team_id}_transfers",
        "picks": "entry_{team_id}_event_{gw}_picks",
    }

    def __init__(self, raw_store: Optional[RawStore] = None):
        self.settings = get_settings()
        self.raw_store = raw_store or RawStore()
        self.paths = get_paths()

    def check_endpoint(self, endpoint_key: str, **kwargs) -> Optional[float]:
        """Check freshness of a specific endpoint.

        Returns age in hours if data exists, None if no data.
        Raises StaleDataError if data is stale (unless allow_stale).
        """
        endpoint_template = self.ENDPOINT_MAP.get(endpoint_key)
        if not endpoint_template:
            logger.warning("Unknown endpoint key", key=endpoint_key)
            return None

        endpoint = endpoint_template.format(**kwargs)
        limit_hours = getattr(self.settings.freshness_limits, endpoint_key, 4)

        age_hours = self.raw_store.get_data_age_hours(endpoint)
        if age_hours is None:
            logger.warning("No data found for endpoint", endpoint=endpoint)
            return None

        logger.debug("Freshness check", endpoint=endpoint, age_hours=age_hours, limit_hours=limit_hours)

        if age_hours > limit_hours:
            raise StaleDataError(
                f"Data stale: {endpoint} is {age_hours:.1f}h old (limit: {limit_hours}h)",
                source=endpoint,
                age_hours=age_hours,
                limit_hours=limit_hours,
            )

        return age_hours

    def check_all_for_gw(self, gw: int, allow_stale: bool = False) -> Dict[str, float]:
        """Check freshness for all endpoints needed for a gameweek analysis."""
        settings = get_settings()
        team_id = settings.team_id

        ages = {}
        stale_warnings = []

        # Core endpoints
        for key in ["bootstrap", "fixtures", "entry", "entry_history", "entry_transfers"]:
            try:
                age = self.check_endpoint(key, team_id=team_id)
                if age is not None:
                    ages[key] = age
            except StaleDataError as e:
                if allow_stale:
                    stale_warnings.append(str(e))
                    # Try to get age anyway
                    endpoint = self.ENDPOINT_MAP[key].format(team_id=team_id)
                    age = self.raw_store.get_data_age_hours(endpoint)
                    if age:
                        ages[key] = age
                else:
                    raise

        # GW-specific endpoints
        for key in ["live", "picks"]:
            try:
                age = self.check_endpoint(key, team_id=team_id, gw=gw)
                if age is not None:
                    ages[key] = age
            except StaleDataError as e:
                if allow_stale:
                    stale_warnings.append(str(e))
                    endpoint = self.ENDPOINT_MAP[key].format(team_id=team_id, gw=gw)
                    age = self.raw_store.get_data_age_hours(endpoint)
                    if age:
                        ages[key] = age
                else:
                    raise

        return {"ages": ages, "warnings": stale_warnings}

    def check_idle_freshness(self) -> Dict[str, float]:
        """Check freshness with idle limits (when no GW is live/pending)."""
        settings = get_settings()
        team_id = settings.team_id
        idle_limit = settings.freshness_limit_idle

        ages = {}
        for key in ["bootstrap", "fixtures", "entry", "entry_history", "entry_transfers"]:
            endpoint = self.ENDPOINT_MAP[key].format(team_id=team_id)
            age_hours = self.raw_store.get_data_age_hours(endpoint)
            if age_hours is not None:
                ages[key] = age_hours
                if age_hours > idle_limit:
                    logger.warning("Idle data stale", endpoint=endpoint, age_hours=age_hours, limit=idle_limit)

        return ages