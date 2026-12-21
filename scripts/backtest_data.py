#!/usr/bin/env python3
"""Download and process backtest data from vaastav/Fantasy-Premier-League.

Downloads merged_gw.csv for each season from github.com/vaastav/Fantasy-Premier-League
(data/<season>/gws/) into data/backtest/<season>.csv.
"""
import sys
from pathlib import Path
import pandas as pd
import requests
from io import StringIO

# Seasons available in vaastav/Fantasy-Premier-League (as of 2026)
# Format: "YYYY-YY" - check what's available
BASE_URL = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data"

def get_available_seasons() -> list[str]:
    """Get list of available seasons from the repo."""
    # Known seasons from vaastav repo
    # They use format like "2016-17", "2017-18", ..., "2024-25", "2025-26"
    seasons = []
    for year in range(2016, 2026):
        seasons.append(f"{year}-{str(year+1)[-2:]}")
    return seasons


def download_merged_gw(season: str) -> pd.DataFrame | None:
    """Download merged_gw.csv for a season."""
    url = f"{BASE_URL}/{season}/gws/merged_gw.csv"
    try:
        resp = requests.get(url, timeout=30)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        df = pd.read_csv(StringIO(resp.text))
        return df
    except Exception as e:
        print(f"  Error downloading {season}: {e}")
        return None


def check_columns(df: pd.DataFrame, season: str) -> dict:
    """Check for required columns."""
    required = {
        "points": ["total_points", "points"],
        "minutes": ["minutes"],
        "round": ["round", "GW", "gw"],
        "opponent": ["opponent_team", "opponent", "opposition"],
        "home_away": ["was_home", "home_away", "venue"],
        "ownership": ["selected", "selected_by", "ownership", "transfers_balance"],
        "price": ["value", "price", "cost", "now_cost"],
    }

    found = {}
    missing = {}
    for key, aliases in required.items():
        found_col = None
        for alias in aliases:
            if alias in df.columns:
                found_col = alias
                break
        if found_col:
            found[key] = found_col
        else:
            missing[key] = aliases

    return {"found": found, "missing": missing}


def check_double_gameweeks(df: pd.DataFrame, season: str, round_col: str) -> dict:
    """Check for double gameweeks (multiple rows per player per round)."""
    # Count rows per player per round
    dupe_counts = df.groupby(["element", round_col]).size().reset_index(name="count")
    double_gws = dupe_counts[dupe_counts["count"] > 1]

    result = {
        "total_duplicate_rows": int(double_gws["count"].sum()) - len(double_gws) if len(double_gws) > 0 else 0,
        "players_with_dgw": len(double_gws),
        "total_dgw_rows": int(double_gws["count"].sum()),
    }

    # Show some examples
    if len(double_gws) > 0:
        examples = double_gws.head(5)
        print(f"  Double GW examples for {season}:")
        for _, row in examples.iterrows():
            player_rows = df[(df["element"] == row["element"]) & (df[round_col] == row[round_col])]
            print(f"  Player {row['element']}, GW{row[round_col]}: {row['count']} rows")
            for _, pr in player_rows.head(3).iterrows():
                pts_col = "total_points" if "total_points" in df.columns else "points"
                print(f"    pts={pr.get(pts_col, '?')}, min={pr.get('minutes', '?')}")

    return result


def main():
    print("=" * 60)
    print("FPL Backtest Data Loader")
    print("=" * 60)

    seasons = get_available_seasons()
    print(f"\nChecking {len(seasons)} seasons: {', '.join(seasons)}")

    output_dir = Path("data/backtest")
    output_dir.mkdir(parents=True, exist_ok=True)

    found_seasons = []
    all_results = {}

    for season in seasons:
        print(f"\n--- {season} ---")
        df = download_merged_gw(season)

        if df is None:
            print(f"  Not found (404)")
            continue

        found_seasons.append(season)

        # Save
        output_path = output_dir / f"{season}.csv"
        df.to_csv(output_path, index=False)
        print(f"  Saved to {output_path} ({len(df):,} rows)")

        # Column names
        print(f"  Columns ({len(df.columns)}): {', '.join(df.columns[:10])}{'...' if len(df.columns) > 10 else ''}")

        # Sample rows
        print(f"  Sample rows:")
        print(df.head(3).to_string())

        # Check required columns
        col_check = check_columns(df, season)
        print(f"  Required columns:")
        for k, v in col_check["found"].items():
            print(f"    {k}: {v} [OK]")
        for k, v in col_check["missing"].items():
            print(f"    {k}: MISSING (tried: {', '.join(v)})")

        # Check double gameweeks
        round_col = None
        for c in ["round", "GW", "gw", "Round"]:
            if c in df.columns:
                round_col = c
                break
        if round_col:
            dgw_result = check_double_gameweeks(df, season, round_col)
            print(f"  Double GW check: {dgw_result['players_with_dgw']} players with multiple rows in same GW")
            print(f"  Total duplicate rows: {dgw_result['total_duplicate_rows']}")
        else:
            print(f"  No round/GW column found for DGW check")

        all_results[season] = {
            "rows": len(df),
            "columns": list(df.columns),
            "col_check": col_check,
            "dgw": dgw_result if round_col else None,
        }

    print(f"\n{'='*60}")
    print(f"SUMMARY: {len(found_seasons)} seasons downloaded")
    print(f"{'='*60}")
    for s in found_seasons:
        r = all_results[s]
        print(f"  {s}: {r['rows']:,} rows, {len(r['columns'])} columns")
        if r["dgw"]:
            print(f"    DGW: {r['dgw']['players_with_dgw']} players, {r['dgw']['total_duplicate_rows']} extra rows")

    print(f"\nFiles saved to: {output_dir.absolute()}")


if __name__ == "__main__":
    main()