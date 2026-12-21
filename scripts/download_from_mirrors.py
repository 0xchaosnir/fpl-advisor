#!/usr/bin/env python3
"""
FPL Data Fetcher - Downloads from known working GitHub mirrors
"""
import json
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent
RAW_DIR = BASE_DIR / "raw"
TEAM_ID = 2219909
USER_AGENT = "fpl-advisor/0.1"

# Known working FPL data mirrors
MIRRORS = [
    # BetaBoyz mirror (commonly used)
    {
        "name": "BetaBoyz mirror 1",
        "bootstrap": "https://raw.githubusercontent.com/BetaBoyz/FPL-API-Data/main/bootstrap-static.json",
    },
    # FPL Data mirrors
    {
        "name": "FPL Data mirror",
        "bootstrap": "https://raw.githubusercontent.com/julianmichael/fantasy-premier-league-data/master/bootstrap-static.json",
    },
]

# Alternative: use raw.githubusercontent.com with different paths
ALT_MIRRORS = [
    "https://raw.githubusercontent.com/nivinne/FPL-Data/main/bootstrap-static.json",
    "https://raw.githubusercontent.com/robinhouston/FPL-data/master/bootstrap-static.json",
    "https://raw.githubusercontent.com/ajay05/fpl-data/main/bootstrap-static.json",
]


def download_json(url: str, name: str = "") -> dict:
    """Download JSON from URL."""
    print(f"  Downloading from: {name or url[-50:]}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"    HTTP {e.code}")
        return None
    except Exception as e:
        print(f"    Error: {e}")
        return None


def load_from_cache(endpoint: str, team_id: int = None, gw: int = None) -> dict:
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
    
    import glob
    if endpoint in ["picks", "live", "element_summary"]:
        files = glob.glob(str(RAW_DIR / pattern / "*.json"))
    else:
        files = list(endpoint_dir.glob("*.json"))
    
    if files:
        latest = max(files, key=lambda f: Path(f).stat().st_mtime)
        with open(latest) as f:
            return json.load(f)
    return None


def main():
    """Download FPL data from mirrors."""
    print("=== FPL Data Fetch from GitHub Mirrors ===\n")
    
    # Try to get bootstrap from mirror
    bootstrap = None
    
    # First try standard mirrors
    for mirror in MIRRORS:
        bootstrap = download_json(mirror["bootstrap"], mirror["name"])
        if bootstrap:
            break
    
    # Try alternative mirrors
    if not bootstrap:
        for url in ALT_MIRRORS:
            bootstrap = download_json(url)
            if bootstrap:
                break
    
    # If all mirrors fail, use cached data
    if not bootstrap:
        print("\nAll mirrors failed, using cached data...")
        bootstrap = load_from_cache("bootstrap")
        if bootstrap:
            print("  Loaded from cache successfully")
    
    if bootstrap:
        # Save bootstrap
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = RAW_DIR / "bootstrap-static"
        path.mkdir(parents=True, exist_ok=True)
        with open(path / f"{timestamp}.json", "w") as f:
            json.dump(bootstrap, f, indent=2)
        print(f"\n  Teams: {len(bootstrap.get('teams', []))}")
        print(f"  Players: {len(bootstrap.get('elements', []))}")
        print(f"  Events: {len(bootstrap.get('events', []))}")
        
        # Try to get fixtures from cached data
        fixtures = load_from_cache("fixtures")
        if fixtures:
            with open(path.parent / "fixtures" / f"{timestamp}.json", "w") as f:
                json.dump(fixtures, f, indent=2)
            print(f"\nFixtures: {len(fixtures) if isinstance(fixtures, list) else len(fixtures)}")
        
        # Try entry data
        entry = load_from_cache("entry")
        if entry:
            print(f"\nEntry: Team rank {entry.get('entry_rank', 'N/A')}")
        
        entry_history = load_from_cache("entry_history")
        if entry_history:
            print(f"Entry history: {len(entry_history.get('current', []))} gameweeks")
    else:
        print("\nNo bootstrap data available!")
    
    print("\n=== Download Complete ===")


if __name__ == "__main__":
    main()