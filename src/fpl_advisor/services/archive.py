"""Archive service - season rollover and data export."""
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional
import shutil
import json

from ..data.db import Database
from ..paths import get_paths
from ..clock import get_clock


@dataclass
class ArchiveResult:
    """Result of archive operation."""
    season: str
    archive_path: str
    tables_archived: List[str]
    rows_archived: int


class ArchiveService:
    """Archive season data for rollover."""

    def __init__(self, db: Database):
        self.db = db

    def archive_season(self, season: str, force: bool = False) -> ArchiveResult:
        """
        Archive all data for a season to a separate directory.
        """
        paths = get_paths()
        archive_dir = paths.base_path / "archive" / f"season_{season.replace('/', '-')}"

        if archive_dir.exists():
            if not force:
                raise ValueError(f"Archive {archive_dir} already exists. Use --force to overwrite.")
            shutil.rmtree(archive_dir)

        archive_dir.mkdir(parents=True, exist_ok=True)

        # Tables to archive
        tables = [
            "teams", "players", "fixtures", "player_gw",
            "my_picks", "my_gw", "my_transfers",
            "snapshots", "decisions"
        ]

        rows_total = 0
        for table in tables:
            # Export to JSON
            rows = self.db.fetchall(f"SELECT * FROM {table}")
            if rows:
                out_file = archive_dir / f"{table}.json"
                with open(out_file, "w") as f:
                    json.dump(rows, f, indent=2, default=str)
                rows_total += len(rows)

        # Copy raw data
        raw_src = paths.base_path / "raw"
        raw_dst = archive_dir / "raw"
        if raw_src.exists():
            shutil.copytree(raw_src, raw_dst)

        # Copy config
        config_src = paths.base_path / "config"
        config_dst = archive_dir / "config"
        if config_src.exists():
            shutil.copytree(config_src, config_dst)

        # Write metadata
        metadata = {
            "season": season,
            "archived_at": get_clock().now().isoformat(),
            "tables": tables,
            "rows_archived": rows_total,
        }
        with open(archive_dir / "metadata.json", "w") as f:
            json.dump(metadata, f, indent=2, default=str)

        return ArchiveResult(
            season=season,
            archive_path=str(archive_dir),
            tables_archived=tables,
            rows_archived=rows_total,
        )