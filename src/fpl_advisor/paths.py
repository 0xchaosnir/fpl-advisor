"""Path management for FPL Advisor."""
from pathlib import Path
import os
from typing import Optional


class Paths:
    """Manages all filesystem paths for the application."""

    def __init__(self, base_path: Optional[Path] = None):
        if base_path is None:
            base_path = Path(os.environ.get("FPL_BASE_PATH", Path.cwd()))
        self.base_path = base_path.resolve()

        # Config
        self.config_dir = self.base_path / "config"
        self.settings_file = self.config_dir / "settings.yaml"
        self.settings_example = self.config_dir / "settings.example.yaml"
        self.rules_file = self.config_dir / "rules.yaml"
        self.teams_file = self.config_dir / "teams.yaml"

        # Data directories
        self.raw_dir = self.base_path / "raw"
        self.data_dir = self.base_path / "data"
        self.snapshots_dir = self.base_path / "snapshots"

        # Database
        self.db_file = self.data_dir / "fpl.db"

        # Test fixtures
        self.fixtures_dir = self.base_path / "tests" / "fixtures"

    def ensure_dirs(self) -> None:
        """Create all necessary directories."""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.fixtures_dir.mkdir(parents=True, exist_ok=True)

    def raw_endpoint_path(self, endpoint: str) -> Path:
        """Get path for raw endpoint directory."""
        safe_endpoint = endpoint.replace("/", "_").replace("{", "").replace("}", "")
        return self.raw_dir / safe_endpoint

    def snapshot_path(self, timestamp: str) -> Path:
        """Get path for snapshot file."""
        return self.snapshots_dir / f"snapshot_{timestamp}.json"


# Global paths instance
_paths: Optional[Paths] = None


def get_paths() -> Paths:
    """Get the global paths instance."""
    global _paths
    if _paths is None:
        _paths = Paths()
    return _paths


def set_paths(paths: Paths) -> None:
    """Set the global paths instance (for testing)."""
    global _paths
    _paths = paths