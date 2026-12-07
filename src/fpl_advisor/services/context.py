"""Service context - shared dependencies for commands."""
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from fpl_advisor.clock import Clock, SystemClock, get_clock, set_clock
from fpl_advisor.config import Settings, Rules, get_settings, get_rules, load_settings, load_rules
from fpl_advisor.data.db import Database
from fpl_advisor.data.fetcher import FplFetcher
from fpl_advisor.data.raw_store import RawStore
from fpl_advisor.paths import Paths, get_paths, set_paths
from fpl_advisor.validate.runner import ValidationRunner


@dataclass
class ServiceContext:
    """Shared context for all services."""

    settings: Settings
    rules: Rules
    paths: Paths
    clock: Clock
    db: Database
    raw_store: RawStore
    fetcher: FplFetcher
    validator: ValidationRunner

    @classmethod
    def create(
        cls,
        base_path: Optional[Path] = None,
        settings_path: Optional[Path] = None,
        rules_path: Optional[Path] = None,
        clock: Optional[Clock] = None,
        fetcher: Optional[FplFetcher] = None,
    ) -> "ServiceContext":
        """Create a new service context."""
        # Set up paths
        if base_path:
            paths = Paths(base_path)
            set_paths(paths)
        else:
            paths = get_paths()
        paths.ensure_dirs()

        # Load config
        settings = load_settings(settings_path)
        rules = load_rules(rules_path)

        # Set clock
        if clock:
            set_clock(clock)
        else:
            clock = get_clock()

        # Initialize components
        db = Database(paths.db_file)
        raw_store = RawStore(paths)
        if fetcher is None:
            fetcher = FplFetcher()
        validator = ValidationRunner(db, raw_store)

        return cls(
            settings=settings,
            rules=rules,
            paths=paths,
            clock=clock,
            db=db,
            raw_store=raw_store,
            fetcher=fetcher,
            validator=validator,
        )


# Global context
_context: Optional[ServiceContext] = None


def get_context() -> ServiceContext:
    """Get global context, creating if necessary."""
    global _context
    if _context is None:
        _context = ServiceContext.create()
    return _context


def set_context(ctx: ServiceContext) -> None:
    """Set global context (for testing)."""
    global _context
    _context = ctx


def reset_context() -> None:
    """Reset global context."""
    global _context
    _context = None