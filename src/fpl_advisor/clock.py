"""Clock abstraction for deterministic time handling."""
from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    """Protocol for clock implementations."""

    def now(self) -> datetime:
        """Return current UTC time."""
        ...


class SystemClock:
    """Real system clock using datetime.now(timezone.utc)."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:
    """Fixed clock for testing - returns a constant time."""

    def __init__(self, fixed_time: datetime):
        if fixed_time.tzinfo is None:
            fixed_time = fixed_time.replace(tzinfo=timezone.utc)
        self._fixed_time = fixed_time

    def now(self) -> datetime:
        return self._fixed_time


# Default clock instance
_default_clock: Clock = SystemClock()


def get_clock() -> Clock:
    """Get the current clock instance."""
    return _default_clock


def set_clock(clock: Clock) -> None:
    """Set the clock instance (for testing)."""
    global _default_clock
    _default_clock = clock