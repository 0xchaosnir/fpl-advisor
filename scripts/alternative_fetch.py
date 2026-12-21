#!/usr/bin/env python3
"""
Alternative FPL Data Fetcher - Uses cached data and GitHub mirrors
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

# Known GitHub mirrors of FPL data (community maintained)
GITHUB_MIRRORS = [
    # BetaBoyz FPL API mirrors
    "https://raw.githubusercontent.com/BetaBoyz/FPL-API-Data/main/",
    # Other potential sources
    "https://fantasy.premierleague.com/api",
]

USER_AGENT = "fpl-advisor/0.1 (+https://github.com/your-repo)"


def make_request(url: str) -> Optional[Dict]:
    """Make HTTP request with error handling."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            if response.status == 200:
                return json.loads(response.read().decode("utf-8"))
            print(f"  HTTP {response.status}: {url}")
            return None
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code}: {url}")
        return None
    except Exception as e:
        print(f"  Error fetching {url}: {e}")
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
        # Find matching files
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


def get_cached_teams() -> Dict:
    """Get cached team data."""
    from tests.conftest import load_fixture
    try:
        return load_fixture("gw14_2026_27/bootstrap.json")
    except:
        # Try to load from raw cache
        bootstrap = load_from_cache("bootstrap")
        if bootstrap:
            return bootstrap
    return {}


def fetch_alternative_bootstrap() -> Optional[Dict]:
    """Try to fetch bootstrap from alternative sources."""
    # First try to use cached data
    cached = load_from_cache("bootstrap")
    if cached:
        print("Using cached bootstrap-static data")
        return cached
    
    # Try GitHub mirror for bootstrap-static
    github_url = "https://raw.githubusercontent.com/BetaBoyz/FPL-API-Data/main/bootstrap-static.json"
    data = make_request(github_url)
    if data:
        print(f"  Fetched bootstrap-static from GitHub mirror")
        return data
    
    # Try direct FPL API (may be rate limited)
    fpl_url = "https://fantasy.premierleague.com/api/bootstrap-static/"
    data = make_request(fpl_url)
    return data


def main():
    """Run alternative data fetch."""
    print("=== Alternative FPL Data Fetch ===\n")
    
    # 1. Get bootstrap data
    print("Fetching bootstrap-static...")
    bootstrap = fetch_alternative_bootstrap()
    
    if bootstrap:
        # Save to cache
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "bootstrap-static"
        path.mkdir(parents=True, exist_ok=True)
        filepath = path / f"{timestamp}.json"
        with open(filepath, "w") as f:
            json.dump(bootstrap, f, indent=2)
        print(f"  Saved cached: {filepath}")
        
        print(f"  Teams: {len(bootstrap.get('teams', []))}")
        print(f"  Players: {len(bootstrap.get('elements', []))}")
        print(f"  Events: {len(bootstrap.get('events', []))}")
    else:
        print("  Failed to fetch bootstrap data")
    
    # 2. Get fixtures
    print("\nFetching fixtures...")
    fixtures = load_from_cache("fixtures")
    if fixtures:
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "fixtures"
        path.mkdir(parents=True, exist_ok=True)
        filepath = path / f"{timestamp}.json"
        with open(filepath, "w") as f:
            json.dump(fixtures, f, indent=2)
        print(f"  Loaded from cache: {len(fixtures)} fixtures")
    else:
        # Try to fetch
        fpl_url = "https://fantasy.premierleague.com/api/fixtures/"
        fixtures = make_request(fpl_url)
        if fixtures:
            with open(filepath, "w") as f:
                json.dump(fixtures, f, indent=2)
            print(f"  Fetched and saved: {len(fixtures)} fixtures")
        else:
            print("  Failed to fetch fixtures")
    
    # 3. Get entry data
    team_id = 2219909
    print(f"\nFetching entry data for team {team_id}...")
    entry = load_from_cache("entry")
    if entry:
        print(f"  Loaded from cache: team rank {entry.get('entry_rank')}")
    else:
        fpl_url = f"https://fantasy.premierleague.com/api/entry/{team_id}/"
        entry = make_request(fpl_url)
        if entry:
            print(f"  Fetched: team rank {entry.get('entry_rank')}")
        else:
            print("  Failed to fetch entry data")
    
    print("\n=== Alternative fetch complete ===")


if __name__ == "__main__":
    main()