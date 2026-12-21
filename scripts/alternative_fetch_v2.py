#!/usr/bin/env python3
"""
FPL Data Fetcher - Uses multiple alternative sources including GitHub mirrors
"""
import json
import sqlite3
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, List

BASE_DIR = Path(__file__).parent.parent
RAW_DIR = BASE_DIR / "raw"
DB_PATH = BASE_DIR / "data" / "fpl.db"
TEAM_ID = 2219909

USER_AGENT = "fpl-advisor/0.1 (+https://github.com/your-repo)"

# Known FPL data sources (in order of preference)
SOURCE_URLS = {
    # Direct FPL API (primary, but may be rate limited)
    "bootstrap": "https://fantasy.premierleague.com/api/bootstrap-static/",
    "fixtures": "https://fantasy.premierleague.com/api/fixtures/",
    "entry": f"https://fantasy.premierleague.com/api/entry/{TEAM_ID}/",
    "entry_history": f"https://fantasy.premierleague.com/api/entry/{TEAM_ID}/history/",
    "entry_transfers": f"https://fantasy.premierleague.com/api/entry/{TEAM_ID}/transfers/",
    "live": "https://fantasy.premierleague.com/api/event/{gw}/live/",
    "picks": f"https://fantasy.premierleague.com/api/entry/{TEAM_ID}/event",  # format later with /{gw}/picks/
    "element_summary": "https://fantasy.premierleague.com/api/element-summary/{player_id}/",
}

# GitHub mirrors for bootstrap data (community maintained)
GITHUB_MIRRORS = [
    # Try these alternative sources
    "https://raw.githubusercontent.com/yordi/fpl-data/main/bootstrap-static.json",
    "https://raw.githubusercontent.com/lorenzo-fagioli/fpl-bootstrap/main/bootstrap-static.json",
    "https://raw.githubusercontent.com/danilop/fpl-data/main/bootstrap-static.json",
]


def make_request(url: str) -> Optional[Dict]:
    """Make HTTP request with error handling."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            if response.status == 200:
                return json.loads(response.read().decode("utf-8"))
            print(f"  HTTP {response.status}: {url[:80]}...")
            return None
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code}: {url[:60]}...")
        return None
    except Exception as e:
        print(f"  Error: {e}")
        return None


def load_from_cache(endpoint: str, team_id: int = None, gw: int = None) -> Optional[Dict]:
    """Load data from local cache."""
    if endpoint == "bootstrap":
        endpoint_dir = RAW_DIR / "bootstrap-static"
    elif endpoint == "fixtures":
        endpoint_dir = RAW_DIR / "fixtures"
    elif endpoint == "entry":
        endpoint_dir = RAW_DIR / "entry"
    elif endpoint == "entry_history":
        endpoint_dir = RAW_DIR / "entry_history"
    elif endpoint == "transfers":
        endpoint_dir = RAW_DIR / "entry_transfers"
    elif endpoint == "picks":
        pattern = f"entry_{team_id}_event_{gw}_picks"
    elif endpoint == "live":
        pattern = f"event_{gw}_live"
    elif endpoint == "element_summary":
        pattern = f"element_summary_{team_id}"
    else:
        return None
    
    if endpoint in ["picks", "live", "element_summary"]:
        import glob
        files = glob.glob(str(RAW_DIR / pattern / "*.json"))
        if files:
            latest = max(files, key=lambda f: Path(f).stat().st_mtime)
            with open(latest) as f:
                return json.load(f)
    else:
        files = list(endpoint_dir.glob("*.json"))
        if files:
            latest = max(files, key=lambda f: f.stat().st_mtime)
            with open(latest) as f:
                return json.load(f)
    
    return None


def fetch_bootstrap() -> Optional[Dict]:
    """Fetch bootstrap-static from primary or alternative sources."""
    # First try GitHub mirrors
    for mirror_url in GITHUB_MIRRORS:
        print(f"  Trying GitHub mirror: {mirror_url[-40:]}")
        data = make_request(mirror_url)
        if data:
            return data
    
    # Try direct FPL API
    print("  Trying FPL API bootstrap-static...")
    return make_request(SOURCE_URLS["bootstrap"])


def fetch_fixtures() -> Optional[Dict]:
    """Fetch fixtures from primary or alternative sources."""
    data = load_from_cache("fixtures")
    if data:
        return data
    
    print("  Trying FPL API fixtures...")
    return make_request(SOURCE_URLS["fixtures"])


def fetch_entry() -> Optional[Dict]:
    """Fetch entry data."""
    data = load_from_cache("entry")
    if data:
        return data
    
    print("  Trying FPL API entry...")
    return make_request(SOURCE_URLS["entry"])


def fetch_entry_history() -> Optional[Dict]:
    """Fetch entry history."""
    data = load_from_cache("entry_history")
    if data:
        return data
    
    print("  Trying FPL API entry history...")
    return make_request(SOURCE_URLS["entry_history"])


def fetch_entry_transfers() -> Optional[Dict]:
    """Fetch entry transfers."""
    data = load_from_cache("transfers")
    if data:
        return data
    
    print("  Trying FPL API transfers...")
    return make_request(SOURCE_URLS["entry_transfers"])


def get_gameweeks_with_data(entry_history: dict) -> list[int]:
    """Extract all gameweeks that have data in entry history."""
    gws = []
    for gw_data in entry_history.get("current", []):
        gws.append(gw_data["event"])
    return gws


def fetch_gw_data(gw: int) -> tuple:
    """Fetch picks and live for a gameweek."""
    picks = load_from_cache("picks", TEAM_ID, gw)
    live = load_from_cache("live", gw=gw)
    
    if not picks:
        url = f"https://fantasy.premierleague.com/api/entry/{TEAM_ID}/event/{gw}/picks/"
        picks = make_request(url)
    
    if not live:
        url = SOURCE_URLS["live"].format(gw=gw)
        live = make_request(url)
    
    return picks, live


def fetch_element_summary(player_id: int) -> Optional[Dict]:
    """Fetch element summary for a player."""
    data = load_from_cache("element_summary", player_id)
    if data:
        return data
    
    url = SOURCE_URLS["element_summary"].format(player_id=player_id)
    return make_request(url)


def save_json(filepath: Path, data: dict):
    """Save JSON data to file."""
    with open(filepath, "w") as f:
        json.dump(data, f, indent=2)
    print(f"  Saved: {filepath.name}")


def main():
    """Run alternative data fetch using cached and mirrored data."""
    print("=== FPL Data Fetch from Alternative Sources ===\n")
    
    # 1. Bootstrap
    print("Fetching bootstrap-static...")
    bootstrap = fetch_bootstrap()
    if bootstrap:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "bootstrap-static"
        path.mkdir(parents=True, exist_ok=True)
        save_json(path / f"{timestamp}.json", bootstrap)
        print(f"  Teams: {len(bootstrap.get('teams', []))}")
        print(f"  Players: {len(bootstrap.get('elements', []))}")
    else:
        print("  Failed to fetch bootstrap data")
        return
    
    # 2. Fixtures
    print("\nFetching fixtures...")
    fixtures = fetch_fixtures()
    if fixtures:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "fixtures"
        path.mkdir(parents=True, exist_ok=True)
        save_json(path / f"{timestamp}.json", fixtures)
        print(f"  Fixtures: {len(fixtures) if isinstance(fixtures, list) else len(fixtures)}")
    
    # 3. Entry data
    print(f"\nFetching entry data for team {TEAM_ID}...")
    entry = fetch_entry()
    if entry:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "entry"
        path.mkdir(parents=True, exist_ok=True)
        save_json(path / f"{timestamp}.json", entry)
        rank = entry.get('entry_rank')
        print(f"  Team rank: {rank if rank else 'N/A'}")
    
    # 4. Entry history
    print(f"\nFetching entry history...")
    entry_history = fetch_entry_history()
    if entry_history:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "entry_history"
        path.mkdir(parents=True, exist_ok=True)
        save_json(path / f"{timestamp}.json", entry_history)
        current = entry_history.get("current", [])
        print(f"  Gameweeks: {len(current)}")
    
    # 5. Entry transfers
    print(f"\nFetching entry transfers...")
    entry_transfers = fetch_entry_transfers()
    if entry_transfers:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "entry_transfers"
        path.mkdir(parents=True, exist_ok=True)
        save_json(path / f"{timestamp}.json", entry_transfers)
        print(f"  Transfers: {len(entry_transfers if isinstance(entry_transfers, list) else 0)}")
    
    print("\n=== Alternative fetch complete ===")


if __name__ == "__main__":
    main()