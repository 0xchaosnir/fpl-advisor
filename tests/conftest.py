"""Shared pytest fixtures."""
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fpl_advisor.clock import FixedClock, set_clock
from fpl_advisor.config import reset_config
from fpl_advisor.data.db import Database
from fpl_advisor.paths import Paths, set_paths
from fpl_advisor.services.context import reset_context

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def tmp_base_path(tmp_path: Path) -> Path:
    """Temporary base path with config copied."""
    # Copy config from repo
    repo_config = Path(__file__).parent.parent / "config"
    tmp_config = tmp_path / "config"
    tmp_config.mkdir()
    for f in ["settings.example.yaml", "rules.yaml", "teams.yaml"]:
        src = repo_config / f
        if src.exists():
            shutil.copy(src, tmp_config / f)

    # Create settings.yaml from example
    shutil.copy(tmp_config / "settings.example.yaml", tmp_config / "settings.yaml")

    set_paths(Paths(tmp_path))
    reset_config()
    reset_context()
    yield tmp_path
    reset_config()
    reset_context()


@pytest.fixture
def fixed_clock() -> FixedClock:
    """Fixed clock at 2026-12-07 12:00 UTC (after GW14 deadline, before GW15)."""
    clock = FixedClock(datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc))
    set_clock(clock)
    yield clock
    from fpl_advisor.clock import SystemClock
    set_clock(SystemClock())


@pytest.fixture
def db(tmp_base_path: Path) -> Database:
    """Fresh database for tests."""
    return Database(tmp_base_path / "data" / "fpl.db")


def load_fixture(name: str) -> dict:
    """Load a frozen fixture JSON file."""
    import json
    with open(FIXTURES_DIR / name) as f:
        return json.load(f)


@pytest.fixture
def bootstrap_data():
    """Frozen bootstrap-static data (GW14 2026/27)."""
    return load_fixture("gw14_2026_27/bootstrap.json")


@pytest.fixture
def fixtures_data():
    """Frozen fixtures data."""
    return load_fixture("gw14_2026_27/fixtures.json")


@pytest.fixture
def entry_history_data():
    """Frozen entry history data."""
    return load_fixture("gw14_2026_27/entry_history.json")


@pytest.fixture
def picks_data():
    """Frozen GW14 picks data."""
    return load_fixture("gw14_2026_27/picks.json")


@pytest.fixture
def live_data():
    """Frozen GW14 live data."""
    return load_fixture("gw14_2026_27/live.json")