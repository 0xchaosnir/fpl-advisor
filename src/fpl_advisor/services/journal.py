"""Journal service - append-only decision log."""
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional
import json

from ..data.db import Database


@dataclass
class JournalEntry:
    """Journal entry for a decision."""
    id: int
    gameweek: int
    kind: str  # 'captain', 'transfer', 'chip', 'note'
    payload_json: str
    model_version: str
    data_as_of: str
    outcome_json: Optional[str]
    outcome_recorded_at: Optional[str]
    resolved: bool


@dataclass
class JournalResult:
    """Journal output."""
    gameweek: Optional[int]
    entries: List[JournalEntry]
    total: int


class JournalService:
    """Manage decision journal."""

    def __init__(self, db: Database):
        self.db = db

    def add_entry(
        self,
        gameweek: int,
        kind: str,
        payload: dict,
        model_version: str,
    ) -> int:
        """Add a journal entry."""
        from ..clock import get_clock
        data_as_of = get_clock().now().isoformat()

        sql = """
        INSERT INTO decisions (gameweek, kind, payload_json, model_version, data_as_of)
        VALUES (?, ?, ?, ?, ?)
        """
        with self.db._conn() as conn:
            cursor = conn.execute(sql, (
                gameweek, kind, json.dumps(payload), model_version, data_as_of
            ))
            conn.commit()
            return cursor.lastrowid

    def resolve_entry(self, entry_id: int, outcome: dict) -> None:
        """Record outcome for a journal entry."""
        sql = """
        UPDATE decisions SET
            outcome_json = ?,
            outcome_recorded_at = ?,
            resolved = 1
        WHERE id = ?
        """
        from ..clock import get_clock
        self.db.execute(sql, (
            json.dumps(outcome),
            get_clock().now().isoformat(),
            entry_id,
        ))

    def get_entries(
        self,
        gameweek: Optional[int] = None,
        kind: Optional[str] = None,
        resolved_only: bool = False,
    ) -> List[JournalEntry]:
        """Get journal entries with optional filters."""
        where = []
        params = []

        if gameweek is not None:
            where.append("gameweek = ?")
            params.append(gameweek)
        if kind is not None:
            where.append("kind = ?")
            params.append(kind)
        if resolved_only:
            where.append("resolved = 1")

        where_clause = "WHERE " + " AND ".join(where) if where else ""
        sql = f"SELECT * FROM decisions {where_clause} ORDER BY gameweek, id"

        rows = self.db.fetchall(sql, tuple(params))
        entries = []
        for row in rows:
            entries.append(JournalEntry(
                id=row["id"],
                gameweek=row["gameweek"],
                kind=row["kind"],
                payload_json=row["payload_json"],
                model_version=row["model_version"],
                data_as_of=row["data_as_of"],
                outcome_json=row["outcome_json"],
                outcome_recorded_at=row["outcome_recorded_at"],
                resolved=bool(row["resolved"]),
            ))
        return entries

    def get_journal(self, gameweek: Optional[int] = None) -> list:
        """Get journal for display."""
        entries = self.get_entries(gameweek=gameweek)
        return [
            {
                "id": e.id,
                "gameweek": e.gameweek,
                "kind": e.kind,
                "payload": json.loads(e.payload_json),
                "model_version": e.model_version,
                "data_as_of": e.data_as_of,
                "outcome": json.loads(e.outcome_json) if e.outcome_json else None,
                "outcome_recorded_at": e.outcome_recorded_at,
                "resolved": e.resolved,
            }
            for e in entries
        ]