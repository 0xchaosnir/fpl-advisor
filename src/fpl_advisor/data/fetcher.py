"""Async FPL API fetcher with rate limiting, retries, and raw storage."""
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from fpl_advisor.clock import get_clock
from fpl_advisor.errors import ApiError
from fpl_advisor.logging import get_logger
from fpl_advisor.paths import get_paths
from fpl_advisor.data.api_models import (
    BootstrapStatic,
    ElementSummary,
    Entry,
    EntryHistory,
    Fixture,
    LiveData,
    PicksResponse,
    Transfer,
)
from fpl_advisor.data.ratelimit import rate_limit

T = TypeVar("T", bound=BaseModel)

logger = get_logger(__name__)

BASE_URL = "https://fantasy.premierleague.com/api"
USER_AGENT = "fpl-advisor/0.1 (+https://github.com/your-repo)"


class CircuitBreaker:
    """Circuit breaker for API failures."""

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout: float = 60.0,
        half_open_requests: int = 1,
    ):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_requests = half_open_requests

        self._failures = 0
        self._last_failure_time: Optional[float] = None
        self._state = "closed"  # closed, open, half-open
        self._half_open_successes = 0

    @property
    def state(self) -> str:
        if self._state == "open":
            if self._last_failure_time and (
                time.monotonic() - self._last_failure_time > self.recovery_timeout
            ):
                self._state = "half-open"
                self._half_open_successes = 0
        return self._state

    def record_success(self) -> None:
        if self._state == "half-open":
            self._half_open_successes += 1
            if self._half_open_successes >= self.half_open_requests:
                self._state = "closed"
                self._failures = 0
        elif self._state == "closed":
            self._failures = 0

    def record_failure(self) -> None:
        self._failures += 1
        self._last_failure_time = time.monotonic()
        if self._failures >= self.failure_threshold:
            self._state = "open"

    def can_execute(self) -> bool:
        return self.state != "open"


class FplFetcher:
    """Async FPL API fetcher with rate limiting, retries, and raw storage."""

    def __init__(
        self,
        base_url: str = BASE_URL,
        user_agent: str = USER_AGENT,
        max_retries: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
    ):
        self.base_url = base_url
        self.user_agent = user_agent
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay

        self._client: Optional[httpx.AsyncClient] = None
        self._circuit_breaker = CircuitBreaker()
        self._paths = get_paths()

    async def __aenter__(self):
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0),
            headers={"User-Agent": self.user_agent},
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._client:
            await self._client.aclose()

    def _get_endpoint_dir(self, endpoint: str) -> Path:
        """Get directory for raw endpoint storage."""
        safe_endpoint = endpoint.replace("/", "_").replace("{", "").replace("}", "")
        return self._paths.raw_endpoint_path(safe_endpoint)

    def _save_raw(self, endpoint: str, data: Dict[str, Any]) -> None:
        """Save raw response to timestamped file."""
        timestamp = get_clock().now().strftime("%Y%m%d_%H%M%S")
        endpoint_dir = self._get_endpoint_dir(endpoint)
        endpoint_dir.mkdir(parents=True, exist_ok=True)
        filepath = endpoint_dir / f"{timestamp}.json"
        with open(filepath, "w") as f:
            json.dump(data, f, indent=2)
        logger.debug("Saved raw response", endpoint=endpoint, path=str(filepath))

    async def _fetch_with_retry(
        self,
        url: str,
        model: Type[T],
        endpoint: str,
    ) -> T:
        """Fetch with exponential backoff retry."""
        if not self._circuit_breaker.can_execute():
            raise ApiError(
                "Circuit breaker open - too many recent failures",
                endpoint=endpoint,
            )

        last_error = None
        delay = self.base_delay

        for attempt in range(self.max_retries + 1):
            try:
                await rate_limit()
                response = await self._client.get(url)

                # Handle 503 - game updating, not a failure
                if response.status_code == 503:
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait = int(retry_after)
                        except ValueError:
                            wait = 5
                    else:
                        wait = 5
                    logger.info(
                        "Game updating (503), waiting",
                        endpoint=endpoint,
                        wait_seconds=wait,
                    )
                    await asyncio.sleep(wait)
                    continue

                response.raise_for_status()
                data = response.json()

                # Save raw response
                self._save_raw(endpoint, data)

                # Parse with Pydantic
                try:
                    result = model(**data)
                    self._circuit_breaker.record_success()
                    return result
                except ValidationError as e:
                    logger.warning(
                        "Pydantic validation warning (extra=ignore will drop unknown fields)",
                        endpoint=endpoint,
                        errors=e.errors()[:5],  # Log first 5 errors
                    )
                    # With extra="ignore", this shouldn't fail, but just in case
                    result = model.model_validate(data)
                    self._circuit_breaker.record_success()
                    return result

            except httpx.HTTPStatusError as e:
                last_error = e
                if e.response.status_code >= 500:
                    logger.warning(
                        "Server error, will retry",
                        endpoint=endpoint,
                        status=e.response.status_code,
                        attempt=attempt + 1,
                    )
                else:
                    # Client error - don't retry
                    self._circuit_breaker.record_failure()
                    raise ApiError(
                        f"HTTP {e.response.status_code}: {e.response.text}",
                        status_code=e.response.status_code,
                        endpoint=endpoint,
                    )

            except httpx.RequestError as e:
                last_error = e
                logger.warning(
                    "Request error, will retry",
                    endpoint=endpoint,
                    error=str(e),
                    attempt=attempt + 1,
                )

            except Exception as e:
                last_error = e
                logger.warning(
                    "Unexpected error, will retry",
                    endpoint=endpoint,
                    error=str(e),
                    attempt=attempt + 1,
                )

            # Exponential backoff
            if attempt < self.max_retries:
                await asyncio.sleep(min(delay, self.max_delay))
                delay *= 2

        # All retries exhausted
        self._circuit_breaker.record_failure()
        raise ApiError(
            f"Failed after {self.max_retries + 1} attempts: {last_error}",
            endpoint=endpoint,
        )

    async def fetch_bootstrap(self) -> BootstrapStatic:
        """Fetch bootstrap-static."""
        url = f"{self.base_url}/bootstrap-static/"
        return await self._fetch_with_retry(url, BootstrapStatic, "bootstrap-static")

    async def fetch_fixtures(self) -> List[Fixture]:
        """Fetch all fixtures."""
        url = f"{self.base_url}/fixtures/"
        # Fixtures endpoint returns a list directly, not a dict
        await rate_limit()
        response = await self._client.get(url)
        if response.status_code == 503:
            # Handle 503
            pass
        response.raise_for_status()
        data = response.json()
        self._save_raw("fixtures", data)
        return [Fixture(**f) for f in data]

    async def fetch_entry(self, manager_id: int) -> Entry:
        """Fetch entry summary."""
        url = f"{self.base_url}/entry/{manager_id}/"
        return await self._fetch_with_retry(url, Entry, f"entry_{manager_id}")

    async def fetch_entry_history(self, manager_id: int) -> EntryHistory:
        """Fetch entry history."""
        url = f"{self.base_url}/entry/{manager_id}/history/"
        return await self._fetch_with_retry(
            url, EntryHistory, f"entry_{manager_id}_history"
        )

    async def fetch_entry_transfers(self, manager_id: int) -> List[Transfer]:
        """Fetch entry transfers."""
        url = f"{self.base_url}/entry/{manager_id}/transfers/"
        await rate_limit()
        response = await self._client.get(url)
        response.raise_for_status()
        data = response.json()
        self._save_raw(f"entry_{manager_id}_transfers", data)
        return [Transfer(**t) for t in data]

    async def fetch_picks(self, manager_id: int, gw: int) -> PicksResponse:
        """Fetch picks for a gameweek."""
        url = f"{self.base_url}/entry/{manager_id}/event/{gw}/picks/"
        return await self._fetch_with_retry(
            url, PicksResponse, f"entry_{manager_id}_event_{gw}_picks"
        )

    async def fetch_live(self, gw: int) -> LiveData:
        """Fetch live data for a gameweek."""
        url = f"{self.base_url}/event/{gw}/live/"
        return await self._fetch_with_retry(url, LiveData, f"event_{gw}_live")

    async def fetch_element_summary(self, player_id: int) -> ElementSummary:
        """Fetch element summary for a player."""
        url = f"{self.base_url}/element-summary/{player_id}/"
        return await self._fetch_with_retry(
            url, ElementSummary, f"element_summary_{player_id}"
        )