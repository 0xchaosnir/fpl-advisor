"""Raw data storage - reading saved API responses from disk."""
import json
import glob
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fpl_advisor.paths import get_paths
from fpl_advisor.logging import get_logger

logger = get_logger(__name__)


class RawStore:
    """Read raw API responses from disk."""

    def __init__(self, paths=None):
        self._paths = paths or get_paths()

    def _get_latest_file(self, endpoint: str) -> Optional[Path]:
        """Get the latest raw file for an endpoint."""
        endpoint_dir = self._paths.raw_endpoint_path(endpoint)
        if not endpoint_dir.exists():
            return None
        files = list(endpoint_dir.glob("*.json"))
        if not files:
            return None
        return max(files, key=lambda f: f.stat().st_mtime)

    def _load_json(self, filepath: Path) -> Dict[str, Any]:
        """Load JSON from file."""
        with open(filepath) as f:
            return json.load(f)

    def load_bootstrap(self) -> Optional[Dict[str, Any]]:
        """Load latest bootstrap-static."""
        file = self._get_latest_file("bootstrap-static")
        if file:
            return self._load_json(file)
        return None

    def load_fixtures(self) -> Optional[List[Dict[str, Any]]]:
        """Load latest fixtures."""
        file = self._get_latest_file("fixtures")
        if file:
            return self._load_json(file)
        return None

    def load_entry(self, manager_id: int) -> Optional[Dict[str, Any]]:
        """Load latest entry."""
        file = self._get_latest_file(f"entry_{manager_id}")
        if file:
            return self._load_json(file)
        return None

    def load_entry_history(self, manager_id: int) -> Optional[Dict[str, Any]]:
        """Load latest entry history."""
        file = self._get_latest_file(f"entry_{manager_id}_history")
        if file:
            return self._load_json(file)
        return None

    def load_entry_transfers(self, manager_id: int) -> Optional[List[Dict[str, Any]]]:
        """Load latest entry transfers."""
        file = self._get_latest_file(f"entry_{manager_id}_transfers")
        if file:
            return self._load_json(file)
        return None

    def load_picks(self, manager_id: int, gw: int) -> Optional[Dict[str, Any]]:
        """Load picks for a gameweek."""
        file = self._get_latest_file(f"entry_{manager_id}_event_{gw}_picks")
        if file:
            return self._load_json(file)
        return None

    def load_live(self, gw: int) -> Optional[Dict[str, Any]]:
        """Load live data for a gameweek."""
        file = self._get_latest_file(f"event_{gw}_live")
        if file:
            return self._load_json(file)
        return None

    def load_element_summary(self, player_id: int) -> Optional[Dict[str, Any]]:
        """Load element summary for a player."""
        file = self._get_latest_file(f"element_summary_{player_id}")
        if file:
            return self._load_json(file)
        return None

    def get_data_age_hours(self, endpoint: str) -> Optional[float]:
        """Get age of latest data in hours."""
        file = self._get_latest_file(endpoint)
        if not file:
            return None
        mtime = datetime.fromtimestamp(file.stat().st_mtime)
        now = datetime.now()
        age_seconds = (now - mtime).total_seconds()
        return age_seconds / 3600.0