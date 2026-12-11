"""Health check service."""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

from fpl_advisor.clock import get_clock
from fpl_advisor.config import get_settings, get_rules, get_unverified_rules
from fpl_advisor.data.db import Database
from fpl_advisor.data.raw_store import RawStore
from fpl_advisor.logging import get_logger
from fpl_advisor.validate.runner import ValidationRunner

logger = get_logger(__name__)


@dataclass
class HealthResult:
    """Health check result."""
    schema_version: str
    gw_context: Dict
    data_as_of: Dict[str, Optional[str]]
    model_version: str
    warnings: List[str]
    ok: bool


class HealthService:
    """Health check service."""

    def __init__(
        self,
        db: Database,
        raw_store: RawStore,
        validator: ValidationRunner,
    ):
        self.db = db
        self.raw_store = raw_store
        self.validator = validator
        self.settings = get_settings()
        self.rules = get_rules()

    def check(self, strict: bool = False) -> HealthResult:
        """Run health check."""
        clock = get_clock()
        now = clock.now()

        # Determine gameweek context
        gw_context = self._get_gw_context(now)

        # Check data freshness
        data_as_of = self._get_data_as_of()

        # Get unverified rules
        unverified = get_unverified_rules()
        warnings = []

        if unverified:
            for rule_path in unverified:
                warnings.append(f"rules.yaml:{rule_path} is unverified")

        # Try validation (non-strict)
        try:
            if gw_context["decision_gw"] is not None:
                result = self.validator.run_for_gameweek(
                    gw_context["decision_gw"],
                    allow_stale=True,
                    require_reconciliation=False,
                )
                if result.freshness_warnings:
                    warnings.extend(result.freshness_warnings)
        except Exception as e:
            warnings.append(f"Validation error: {e}")

        # Determine overall OK
        ok = len(warnings) == 0 or not strict

        if strict and warnings:
            ok = False

        return HealthResult(
            schema_version=self.settings.schema_version,
            gw_context=gw_context,
            data_as_of=data_as_of,
            model_version=self.settings.model_version,
            warnings=warnings,
            ok=ok,
        )

    def _get_gw_context(self, now: datetime) -> Dict:
        """Get gameweek context from bootstrap and clock."""
        from ..data.raw_store import RawStore
        raw_store = RawStore()
        bootstrap = raw_store.load_bootstrap()

        if not bootstrap:
            return {
                "review_gw": None,
                "decision_gw": None,
                "live_gw": None,
                "reason": "no_bootstrap",
                "status": "unknown",
                "deadline_utc": None,
                "season": self.rules.season,
            }

        events = bootstrap.get("events", [])
        if not events:
            return {
                "review_gw": None,
                "decision_gw": None,
                "live_gw": None,
                "reason": "no_events",
                "status": "unknown",
                "deadline_utc": None,
                "season": self.rules.season,
            }

        # Find decision_gw: first event with deadline_time > now
        decision_gw = None
        live_gw = None
        review_gw = None

        for event in events:
            deadline = event["deadline_time"]
            if isinstance(deadline, str):
                deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))

            if deadline > now and decision_gw is None:
                decision_gw = event["id"]

            if deadline <= now:
                live_gw = event["id"]
                if event.get("finished") and event.get("data_checked"):
                    review_gw = event["id"]

        # Determine status for decision_gw
        status = "pre_season"
        deadline_utc = None
        if decision_gw:
            for event in events:
                if event["id"] == decision_gw:
                    deadline_utc = event["deadline_time"]
                    deadline = deadline_utc
                    if isinstance(deadline, str):
                        deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
                    if now < deadline:
                        status = "pre_deadline"
                    else:
                        # Check if all fixtures finished
                        finished_count = sum(
                            1 for e in events if e["id"] == decision_gw and e.get("finished")
                        )
                        # Need to check fixtures for this GW
                        status = "live"  # Simplified
                    break

        reason = "clock_derived"
        if decision_gw is None:
            reason = "post_season"

        return {
            "review_gw": review_gw,
            "decision_gw": decision_gw,
            "live_gw": live_gw,
            "reason": reason,
            "status": status,
            "deadline_utc": deadline_utc,
            "season": self.rules.season,
        }

    def _get_data_as_of(self) -> Dict[str, Optional[str]]:
        """Get timestamp of latest data for each source."""
        settings = get_settings()
        team_id = settings.team_id

        endpoints = {
            "bootstrap": "bootstrap-static",
            "fixtures": "fixtures",
            "entry": f"entry_{team_id}",
            "entry_history": f"entry_{team_id}_history",
            "entry_transfers": f"entry_{team_id}_transfers",
        }

        result = {}
        for key, endpoint in endpoints.items():
            file_path = self.raw_store._get_latest_file(endpoint)
            if file_path:
                mtime = datetime.fromtimestamp(file_path.stat().st_mtime, tz=timezone.utc)
                result[key] = mtime.isoformat()
            else:
                result[key] = None

        return result

    def check_staleness(self) -> Dict[str, object]:
        """Check data staleness and return gate status."""
        from datetime import timedelta

        data_as_of = self._get_data_as_of()
        now = datetime.now(timezone.utc)

        # Check player_gw freshness
        freshness_warnings = []
        for key, ts_str in {"bootstrap": "bootstrap", "fixtures": "fixtures"}.items():
            ts_str = getattr(self, '_get_data_as_of')().get(key)
            if ts_str:
                ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                hours_old = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
                if hours_old > 96:
                    result = {"status": "stale", "hours_old": hours_old, "message": f"{key} is {hours_old:.1f}h old (>96h)"}
                elif hours_old > 48:
                    result = {"status": "warning", "hours_old": hours_old, "message": f"{key} is {hours_old:.1f}h old (>48h)"}
                else:
                    result = {"status": "fresh", "hours_old": hours_old}
            else:
                result = {"status": "missing", "message": f"{key} not found"}

        # Overall staleness
        hours_old_list = []
        for key, endpoint in [("bootstrap", "bootstrap"), ("fixtures", "fixtures")]:
            ts_str = getattr(self, '_get_data_as_of')().get(key)
            if ts_str:
                ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                hours_old = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
                hours_old_list.append(hours_old)

        max_hours_old = max(hours_old_list) if hours_old_list else 999

        if max_hours_old > 96:
            gate_status = "blocked"
            gate_message = f"Data is {max_hours_old:.1f}h old (>96h). Run 'fpl refresh' or use --allow-stale"
        elif max_hours_old > 48:
            gate_status = "warning"
            gate_message = f"Data is {max_hours_old:.1f}h old (>48h). Consider 'fpl refresh'"
        else:
            gate_status = "fresh"
            gate_message = f"Data is {max_hours_old:.1f}h old"

        return {
            "gate_status": gate_status,
            "gate_message": gate_message,
            "max_hours_old": max_hours_old,
        }