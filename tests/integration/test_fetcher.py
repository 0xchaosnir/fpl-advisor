"""Integration tests for FPL fetcher with respx mocking."""
import pytest
import respx
import httpx
from datetime import datetime, timezone

from fpl_advisor.data.fetcher import FplFetcher


BASE_URL = "https://fantasy.premierleague.com/api"


def make_bootstrap_response():
    return httpx.Response(200, json={
        "events": [], "game_settings": {}, "phases": [],
        "teams": [], "total_players": 0, "elements": [],
        "element_stats": [], "element_types": [], "chips": []
    })


def make_entry_response():
    return httpx.Response(200, json={
        "id": 123, "joined_time": "2020-01-01T00:00:00Z",
        "started_event": 1, "favourite_team": 1,
        "player_first_name": "Test", "player_last_name": "User",
        "player_region_id": 1, "player_region_name": "Region",
        "years_active": 5, "name": "Test Team",
        "name_change_blocked": False, "entered_events": [1],
        "kit": "kit", "last_deadline_bank": 0,
        "last_deadline_value": 1000, "last_deadline_total_transfers": 0
    })


@respx.mock
@pytest.mark.asyncio
async def test_retries_on_500():
    """Should retry on 500 errors."""
    call_count = [0]

    def handler(request):
        call_count[0] += 1
        if call_count[0] < 3:
            return httpx.Response(500, json={"error": "server error"})
        return make_bootstrap_response()

    respx.get(f"{BASE_URL}/bootstrap-static/").mock(side_effect=handler)

    async with FplFetcher(max_retries=3, base_delay=0.01) as fetcher:
        result = await fetcher.fetch_bootstrap()

    assert call_count[0] == 3
    assert result is not None


@respx.mock
@pytest.mark.asyncio
async def test_fails_after_max_retries():
    """Should fail after max retries exhausted."""
    call_count = [0]

    def handler(request):
        call_count[0] += 1
        return httpx.Response(500, json={"error": "server error"})

    respx.get(f"{BASE_URL}/bootstrap-static/").mock(side_effect=handler)

    async with FplFetcher(max_retries=2, base_delay=0.01) as fetcher:
        with pytest.raises(Exception) as exc_info:
            await fetcher.fetch_bootstrap()

    assert call_count[0] == 3  # initial + 2 retries
    assert "Failed after 3 attempts" in str(exc_info.value)


@respx.mock
@pytest.mark.asyncio
async def test_no_retry_on_4xx():
    """Should not retry on 4xx client errors."""
    call_count = [0]

    def handler(request):
        call_count[0] += 1
        return httpx.Response(404, json={"error": "not found"})

    respx.get(f"{BASE_URL}/bootstrap-static/").mock(side_effect=handler)

    async with FplFetcher(max_retries=3, base_delay=0.01) as fetcher:
        with pytest.raises(Exception) as exc_info:
            await fetcher.fetch_bootstrap()

    assert call_count[0] == 1  # no retries


@respx.mock
@pytest.mark.asyncio
async def test_waits_on_503_with_retry_after():
    """Should wait when 503 with Retry-After header."""
    call_count = [0]

    def handler(request):
        call_count[0] += 1
        if call_count[0] == 1:
            return httpx.Response(
                503,
                headers={"Retry-After": "0"},  # 0 seconds for test
                json={"detail": "game updating"}
            )
        return make_bootstrap_response()

    respx.get(f"{BASE_URL}/bootstrap-static/").mock(side_effect=handler)

    async with FplFetcher(max_retries=3, base_delay=0.01) as fetcher:
        result = await fetcher.fetch_bootstrap()

    assert call_count[0] == 2
    assert result is not None


@respx.mock
@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_threshold():
    """Circuit breaker should open after failure threshold."""
    call_count = [0]

    def handler(request):
        call_count[0] += 1
        return httpx.Response(500, json={"error": "server error"})

    respx.get(f"{BASE_URL}/bootstrap-static/").mock(side_effect=handler)

    fetcher = FplFetcher(max_retries=0, base_delay=0.01)
    async with fetcher:
        # Circuit breaker threshold is 5 failures by default
        # Each call with max_retries=0 makes 1 attempt
        for _ in range(5):
            with pytest.raises(Exception):
                await fetcher.fetch_bootstrap()

        # Breaker should now be open
        assert fetcher._circuit_breaker.state == "open"

        # Next call should fail immediately with circuit breaker message
        with pytest.raises(Exception) as exc_info:
            await fetcher.fetch_bootstrap()
        assert "Circuit breaker open" in str(exc_info.value)


@respx.mock
@pytest.mark.asyncio
async def test_fetch_bootstrap():
    respx.get(f"{BASE_URL}/bootstrap-static/").mock(
        return_value=make_bootstrap_response()
    )

    async with FplFetcher() as fetcher:
        result = await fetcher.fetch_bootstrap()

    assert result is not None


@respx.mock
@pytest.mark.asyncio
async def test_fetch_fixtures():
    respx.get(f"{BASE_URL}/fixtures/").mock(
        return_value=httpx.Response(200, json=[])
    )

    async with FplFetcher() as fetcher:
        result = await fetcher.fetch_fixtures()

    assert isinstance(result, list)


@respx.mock
@pytest.mark.asyncio
async def test_fetch_entry():
    respx.get(f"{BASE_URL}/entry/123/").mock(
        return_value=make_entry_response()
    )

    async with FplFetcher() as fetcher:
        result = await fetcher.fetch_entry(123)

    assert result.id == 123