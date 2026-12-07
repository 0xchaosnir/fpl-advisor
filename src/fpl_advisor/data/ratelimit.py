"""Rate limiter for FPL API requests."""
import asyncio
import time
from collections import deque
from typing import Optional


class TokenBucketRateLimiter:
    """Token bucket rate limiter with ~1 request/second."""

    def __init__(self, rate: float = 1.0, burst: int = 1):
        self.rate = rate  # tokens per second
        self.burst = burst
        self._tokens = float(burst)
        self._last_update = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Acquire a token, waiting if necessary."""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_update
            self._tokens = min(self.burst, self._tokens + elapsed * self.rate)
            self._last_update = now

            if self._tokens >= 1:
                self._tokens -= 1
                return

            # Wait for token
            wait_time = (1 - self._tokens) / self.rate
            self._tokens = 0
            self._last_update = now + wait_time

        await asyncio.sleep(wait_time)


class SlidingWindowRateLimiter:
    """Sliding window rate limiter for stricter control."""

    def __init__(self, max_requests: int = 1, window_seconds: float = 1.0):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._requests: deque = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Acquire permission to make a request."""
        async with self._lock:
            now = time.monotonic()
            # Remove old requests outside window
            while self._requests and self._requests[0] <= now - self.window_seconds:
                self._requests.popleft()

            if len(self._requests) < self.max_requests:
                self._requests.append(now)
                return

            # Wait until oldest request expires
            wait_time = self._requests[0] + self.window_seconds - now

        await asyncio.sleep(wait_time)
        async with self._lock:
            self._requests.append(time.monotonic())


# Default rate limiter instance (1 request/second)
_default_limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=1.0)


async def rate_limit() -> None:
    """Wait for rate limiter."""
    await _default_limiter.acquire()


def get_rate_limiter() -> SlidingWindowRateLimiter:
    """Get the global rate limiter."""
    return _default_limiter