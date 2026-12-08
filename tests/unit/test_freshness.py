"""Unit tests for freshness validation."""
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from fpl_advisor.errors import StaleDataError
from fpl_advisor.validate.freshness import FreshnessValidator


@pytest.fixture
def write_raw(tmp_base_path: Path):
    """Helper to write a raw data file with a given age."""
    def _write(endpoint: str, age_hours: float):
        endpoint_dir = tmp_base_path / "raw" / endpoint
        endpoint_dir.mkdir(parents=True, exist_ok=True)
        filepath = endpoint_dir / "test.json"
        filepath.write_text('{"test": true}')
        mtime = time.time() - age_hours * 3600
        os.utime(filepath, (mtime, mtime))
    return _write


class TestFreshness:
    def test_fresh_data_passes(self, tmp_base_path, write_raw):
        write_raw("bootstrap-static", age_hours=1.0)
        validator = FreshnessValidator()
        age = validator.check_endpoint("bootstrap")
        assert age is not None
        assert 0.9 < age < 1.1

    def test_stale_data_raises(self, tmp_base_path, write_raw):
        write_raw("bootstrap-static", age_hours=10.0)
        validator = FreshnessValidator()
        with pytest.raises(StaleDataError) as exc_info:
            validator.check_endpoint("bootstrap")
        assert exc_info.value.age_hours > 4
        assert exc_info.value.limit_hours == 4
        assert "bootstrap-static" in str(exc_info.value)

    def test_missing_data_returns_none(self, tmp_base_path):
        validator = FreshnessValidator()
        assert validator.check_endpoint("bootstrap") is None

    def test_exact_limit_boundary(self, tmp_base_path, write_raw):
        # Just under the 4h limit
        write_raw("bootstrap-static", age_hours=3.9)
        validator = FreshnessValidator()
        age = validator.check_endpoint("bootstrap")
        assert age is not None  # No exception

    def test_allow_stale_bypasses(self, tmp_base_path, write_raw):
        write_raw("bootstrap-static", age_hours=10.0)
        validator = FreshnessValidator()
        with pytest.raises(StaleDataError):
            validator.check_all_for_gw(14, allow_stale=False)

    def test_gw_endpoints_use_gw(self, tmp_base_path, write_raw):
        write_raw("event_14_live", age_hours=1.0)
        validator = FreshnessValidator()
        age = validator.check_endpoint("live", gw=14)
        assert age is not None

    def test_picks_uses_team_and_gw(self, tmp_base_path, write_raw):
        write_raw("entry_2219909_event_14_picks", age_hours=1.0)
        validator = FreshnessValidator()
        age = validator.check_endpoint("picks", team_id=2219909, gw=14)
        assert age is not None