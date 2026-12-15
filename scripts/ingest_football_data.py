"""Ingest Bet365 odds from football-data.co.uk into fixture_odds table.

Usage:
    python scripts/ingest_football_data.py
    python scripts/ingest_football_data.py --dry-run
"""

import argparse
import csv
import io
import sqlite3
import urllib.request
from datetime import datetime, timezone

CSV_URL = "https://www.football-data.co.uk/mmz4281/2627/E0.csv"
SOURCE = "football-data.co.uk"

# CSV name -> DB name (for teams where the CSV uses a different name)
NAME_OVERRIDES = {
    "coventry": "coventry city",
    "hull": "hull city",
    "ipswich": "ipswich town",
    "man united": "man utd",
    "tottenham": "spurs",
}


def fetch_csv() -> str:
    req = urllib.request.Request(CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8")


def load_team_lookup(conn: sqlite3.Connection) -> dict:
    """Return {lower_name: team_id} from teams table."""
    rows = conn.execute("SELECT team_id, name, short_name FROM teams").fetchall()
    lookup = {}
    for team_id, name, short_name in rows:
        if name:
            lookup[name.lower()] = team_id
        if short_name:
            lookup[short_name.lower()] = team_id
    return lookup


def match_team(csv_name: str, lookup: dict) -> int | None:
    """Match CSV team name to team_id in lookup dict."""
    key = csv_name.lower().strip()

    if key in lookup:
        return lookup[key]

    # Try override: "Tottenham" -> "spurs" (which is in lookup)
    if key in NAME_OVERRIDES:
        alt = NAME_OVERRIDES[key]
        if alt in lookup:
            return lookup[alt]

    return None


def find_fixture(conn: sqlite3.Connection, home_id: int, away_id: int) -> int | None:
    """Look up fixture_id in fixtures table."""
    row = conn.execute(
        "SELECT fixture_id FROM fixtures WHERE home_team_id=? AND away_team_id=?",
        (home_id, away_id),
    ).fetchone()
    return row[0] if row else None


def parse_float(val: str) -> float | None:
    if not val or not val.strip():
        return None
    try:
        return float(val)
    except ValueError:
        return None


def main(dry_run: bool = False):
    conn = sqlite3.connect("data/fpl.db")
    conn.row_factory = sqlite3.Row
    lookup = load_team_lookup(conn)

    print(f"Loaded {len(lookup)} team lookup entries")

    csv_text = fetch_csv()
    reader = csv.DictReader(io.StringIO(csv_text))

    inserted = 0
    skipped_no_odds = 0
    skipped_no_team = 0
    skipped_no_fixture = 0
    unmatched = set()
    fetched_at = datetime.now(timezone.utc).isoformat()

    for row in reader:
        home_name = row.get("HomeTeam", "").strip()
        away_name = row.get("AwayTeam", "").strip()
        h_odds = parse_float(row.get("B365H", ""))
        d_odds = parse_float(row.get("B365D", ""))
        a_odds = parse_float(row.get("B365A", ""))
        o_odds = parse_float(row.get("B365>2.5", ""))
        u_odds = parse_float(row.get("B365<2.5", ""))

        if not all([h_odds, d_odds, a_odds]):
            skipped_no_odds += 1
            continue

        home_id = match_team(home_name, lookup)
        away_id = match_team(away_name, lookup)
        if not home_id or not away_id:
            skipped_no_team += 1
            if not home_id:
                unmatched.add(home_name)
            if not away_id:
                unmatched.add(away_name)
            continue

        fixture_id = find_fixture(conn, home_id, away_id)
        if not fixture_id:
            skipped_no_fixture += 1
            continue

        gw = conn.execute(
            "SELECT gameweek FROM fixtures WHERE fixture_id=?", (fixture_id,)
        ).fetchone()[0]

        if not dry_run:
            conn.execute(
                "INSERT OR REPLACE INTO fixture_odds "
                "(fixture_id, gameweek, home_team_id, away_team_id, "
                "home_win_odds, draw_odds, away_win_odds, "
                "over_2_5_odds, under_2_5_odds, source, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fixture_id, gw, home_id, away_id, h_odds, d_odds, a_odds,
                 o_odds, u_odds, SOURCE, fetched_at),
            )
        inserted += 1

    if not dry_run:
        conn.commit()

    conn.close()

    print(f"\nInserted: {inserted}")
    print(f"Skipped (no odds): {skipped_no_odds}")
    print(f"Skipped (unmatched team): {skipped_no_team}")
    print(f"Skipped (no fixture in DB): {skipped_no_fixture}")
    if unmatched:
        print(f"\nUnmatched team names ({len(unmatched)}):")
        for name in sorted(unmatched):
            print(f"  - {name!r}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="Show what would be inserted")
    args = p.parse_args()
    main(dry_run=args.dry_run)
