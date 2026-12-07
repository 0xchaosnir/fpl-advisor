#!/usr/bin/env python3
"""
Phase 0: Backfill script using stdlib urllib.request only.
Fetches data for FPL manager 2219909, season 2026/27.
Rate limited to ~1 request/second.
"""
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime
from typing import Optional

BASE_URL = "https://fantasy.premierleague.com/api"
MANAGER_ID = 2219909
RAW_DIR = Path("raw")
RATE_LIMIT_SECONDS = 1.0
USER_AGENT = "fpl-advisor/0.1 (+https://github.com/your-repo)"


def make_request(url: str) -> Optional[dict]:
    """Make HTTP request with rate limiting and error handling."""
    time.sleep(RATE_LIMIT_SECONDS)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            if response.status == 200:
                return json.loads(response.read().decode("utf-8"))
            elif response.status == 503:
                print(f"  503 Service Unavailable (game updating): {url}")
                return None
            else:
                print(f"  HTTP {response.status}: {url}")
                return None
    except urllib.error.HTTPError as e:
        if e.code == 503:
            print(f"  503 Service Unavailable (game updating): {url}")
            return None
        print(f"  HTTP {e.code}: {url}")
        return None
    except Exception as e:
        print(f"  Error fetching {url}: {e}")
        return None


def save_raw(endpoint: str, data: dict):
    """Save raw response to timestamped file."""
    timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    path = RAW_DIR / endpoint.replace("/", "_")
    path.mkdir(parents=True, exist_ok=True)
    filepath = path / f"{timestamp}.json"
    with open(filepath, "w") as f:
        json.dump(data, f, indent=2)
    print(f"  Saved: {filepath}")


def fetch_bootstrap() -> Optional[dict]:
    """Fetch bootstrap-static."""
    print("Fetching bootstrap-static...")
    url = f"{BASE_URL}/bootstrap-static/"
    data = make_request(url)
    if data:
        save_raw("bootstrap-static", data)
    return data


def fetch_fixtures() -> Optional[dict]:
    """Fetch fixtures."""
    print("Fetching fixtures...")
    url = f"{BASE_URL}/fixtures/"
    data = make_request(url)
    if data:
        save_raw("fixtures", data)
    return data


def fetch_entry() -> Optional[dict]:
    """Fetch entry summary."""
    print(f"Fetching entry/{MANAGER_ID}...")
    url = f"{BASE_URL}/entry/{MANAGER_ID}/"
    data = make_request(url)
    if data:
        save_raw("entry", data)
    return data


def fetch_entry_history() -> Optional[dict]:
    """Fetch entry history."""
    print(f"Fetching entry/{MANAGER_ID}/history/...")
    url = f"{BASE_URL}/entry/{MANAGER_ID}/history/"
    data = make_request(url)
    if data:
        save_raw("entry_history", data)
    return data


def fetch_entry_transfers() -> Optional[dict]:
    """Fetch entry transfers."""
    print(f"Fetching entry/{MANAGER_ID}/transfers/...")
    url = f"{BASE_URL}/entry/{MANAGER_ID}/transfers/"
    data = make_request(url)
    if data:
        save_raw("entry_transfers", data)
    return data


def fetch_picks(gw: int) -> Optional[dict]:
    """Fetch picks for a specific gameweek."""
    print(f"Fetching entry/{MANAGER_ID}/event/{gw}/picks/...")
    url = f"{BASE_URL}/entry/{MANAGER_ID}/event/{gw}/picks/"
    data = make_request(url)
    if data:
        save_raw(f"entry_{MANAGER_ID}_event_{gw}_picks", data)
    return data


def fetch_live(gw: int) -> Optional[dict]:
    """Fetch live data for a specific gameweek."""
    print(f"Fetching event/{gw}/live/...")
    url = f"{BASE_URL}/event/{gw}/live/"
    data = make_request(url)
    if data:
        save_raw(f"event_{gw}_live", data)
    return data


def fetch_element_summary(player_id: int) -> Optional[dict]:
    """Fetch element summary for a player."""
    print(f"Fetching element-summary/{player_id}/...")
    url = f"{BASE_URL}/element-summary/{player_id}/"
    data = make_request(url)
    if data:
        save_raw(f"element_summary_{player_id}", data)
    return data


def get_gameweeks_with_data(entry_history: dict) -> list[int]:
    """Extract all gameweeks that have data in entry history."""
    gws = []
    for gw_data in entry_history.get("current", []):
        gws.append(gw_data["event"])
    return gws


def main():
    print(f"=== Phase 0 Backfill for Manager {MANAGER_ID} ===\n")

    # 1. Bootstrap and fixtures
    bootstrap = fetch_bootstrap()
    if not bootstrap:
        print("Failed to fetch bootstrap, exiting.")
        return
    fixtures = fetch_fixtures()
    if not fixtures:
        print("Failed to fetch fixtures, exiting.")
        return

    # 2. Entry data
    entry = fetch_entry()
    entry_history = fetch_entry_history()
    entry_transfers = fetch_entry_transfers()

    if not entry_history:
        print("Failed to fetch entry history, exiting.")
        return

    # 3. Determine gameweeks with data
    gws_with_data = get_gameweeks_with_data(entry_history)
    print(f"\nGameweeks with data: {gws_with_data}")

    # 4. Fetch picks and live for each GW with data
    all_player_ids = set()
    for gw in gws_with_data:
        picks = fetch_picks(gw)
        if picks:
            for pick in picks.get("picks", []):
                all_player_ids.add(pick["element"])

        live = fetch_live(gw)

    print(f"\nTotal unique players in picks: {len(all_player_ids)}")

    # 5. Fetch element-summary for all players
    print("\nFetching element-summary for all players...")
    for i, player_id in enumerate(sorted(all_player_ids), 1):
        print(f"  [{i}/{len(all_player_ids)}] ", end="")
        fetch_element_summary(player_id)

    print("\n=== Backfill complete ===")

    # Freeze GW14 data for tests
    freeze_gw14()


def freeze_gw14():
    """Copy GW14 data to tests/fixtures/gw14_2026_27/ for golden tests."""
    print("\n=== Freezing GW14 for tests ===")
    fixture_dir = Path("tests/fixtures/gw14_2026_27")
    fixture_dir.mkdir(parents=True, exist_ok=True)

    # Find latest raw files for GW14
    import glob

    # Bootstrap - directory is "bootstrap-static"
    bootstrap_files = glob.glob("raw/bootstrap-static/*.json")
    if bootstrap_files:
        latest = max(bootstrap_files, key=lambda f: Path(f).stat().st_mtime)
        with open(latest) as f:
            data = json.load(f)
        with open(fixture_dir / "bootstrap.json", "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Frozen: bootstrap.json")

    # Fixtures - directory is "fixtures"
    fixture_files = glob.glob("raw/fixtures/*.json")
    if fixture_files:
        latest = max(fixture_files, key=lambda f: Path(f).stat().st_mtime)
        with open(latest) as f:
            data = json.load(f)
        with open(fixture_dir / "fixtures.json", "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Frozen: fixtures.json")

    # Entry history - directory is "entry_history"
    history_files = glob.glob("raw/entry_history/*.json")
    if history_files:
        latest = max(history_files, key=lambda f: Path(f).stat().st_mtime)
        with open(latest) as f:
            data = json.load(f)
        with open(fixture_dir / "entry_history.json", "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Frozen: entry_history.json")

    # GW14 picks
    picks_files = glob.glob(f"raw/entry_{MANAGER_ID}_event_14_picks/*.json")
    if picks_files:
        latest = max(picks_files, key=lambda f: Path(f).stat().st_mtime)
        with open(latest) as f:
            data = json.load(f)
        with open(fixture_dir / "picks.json", "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Frozen: picks.json")

    # GW14 live
    live_files = glob.glob(f"raw/event_14_live/*.json")
    if live_files:
        latest = max(live_files, key=lambda f: Path(f).stat().st_mtime)
        with open(latest) as f:
            data = json.load(f)
        with open(fixture_dir / "live.json", "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Frozen: live.json")

    print(f"\nGW14 frozen to {fixture_dir}")


if __name__ == "__main__":
    main()