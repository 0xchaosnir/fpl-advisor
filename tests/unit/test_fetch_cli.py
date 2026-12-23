"""Test fetch CLI element-summary failure behavior."""
from unittest.mock import AsyncMock, MagicMock, patch

from typer.testing import CliRunner

from fpl_advisor.cli.app import app


class _FakeFetcher:
    """Fetcher that succeeds except element-summary (configurable)."""

    def __init__(self, element_summary_side_effect=None):
        self.fetch_bootstrap = AsyncMock(return_value={"elements": [], "teams": []})
        self.fetch_fixtures = AsyncMock(return_value=[])
        self.fetch_entry = AsyncMock(return_value={})
        self.fetch_entry_history = AsyncMock(return_value={"history": {"past": []}})
        self.fetch_entry_transfers = AsyncMock(return_value=[])
        self.fetch_picks = AsyncMock(return_value={"picks": [], "entry_history": {}})
        self.fetch_live = AsyncMock(return_value={"elements": []})
        if element_summary_side_effect is None:
            self.fetch_element_summary = AsyncMock(return_value={"history": []})
        else:
            self.fetch_element_summary = AsyncMock(side_effect=element_summary_side_effect)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


def _make_ctx(fetcher):
    ctx = MagicMock()
    ctx.fetcher = fetcher
    ctx.db = MagicMock()
    ctx.db.get_finished_gameweeks.return_value = [1]
    ctx.db.get_my_picks.return_value = [{"player_id": 100}, {"player_id": 200}]
    ctx.settings.team_id = 123456
    ctx.raw_store = MagicMock()
    ctx.validator = MagicMock()
    return ctx


def test_fetch_all_element_summaries_fail():
    """All element-summary fetches raise -> exit code 1, summary shows 0/N."""
    fetcher = _FakeFetcher(element_summary_side_effect=Exception("circuit breaker open"))
    ctx = _make_ctx(fetcher)

    runner = CliRunner()
    with patch("fpl_advisor.cli.app.get_context", return_value=ctx), \
         patch("fpl_advisor.cli.app.Normalizer"):
        result = runner.invoke(app, ["fetch"])

    assert result.exit_code == 1, (
        f"Expected exit 1, got {result.exit_code}. Output: {result.output}"
    )
    assert "0/2 succeeded" in result.output, (
        f"Expected '0/2 succeeded' in output. Got: {result.output}"
    )


def test_fetch_all_element_summaries_succeed():
    """All element-summary fetches succeed -> exit code 0."""
    fetcher = _FakeFetcher(element_summary_side_effect=None)
    ctx = _make_ctx(fetcher)

    runner = CliRunner()
    with patch("fpl_advisor.cli.app.get_context", return_value=ctx), \
         patch("fpl_advisor.cli.app.Normalizer"):
        result = runner.invoke(app, ["fetch"])

    assert result.exit_code == 0, (
        f"Expected exit 0, got {result.exit_code}. Output: {result.output}"
    )
    assert "2/2 succeeded" in result.output, (
        f"Expected '2/2 succeeded' in output. Got: {result.output}"
    )
