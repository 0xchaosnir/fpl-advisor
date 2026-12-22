#!/usr/bin/env python3
"""Download real fixture files from vaastav's repo using urllib."""

import urllib.request
import urllib.error
from pathlib import Path

SEASONS = ['2019-20', '2020-21', '2021-22', '2022-23', '2023-24', '2024-25', '2025-26']
BASE_URL = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/{season}/fixtures.csv"
OUTPUT_DIR = Path('data/backtest')


def download_fixtures(season: str) -> bool:
    url = BASE_URL.format(season=season)
    output_path = OUTPUT_DIR / f'real_fixtures_{season}.csv'

    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            content = response.read()
            with open(output_path, 'wb') as f:
                f.write(content)
            print(f"  Downloaded: {output_path}")
            return True
    except urllib.error.HTTPError as e:
        print(f"  {e.code} NOT FOUND: {url}")
        return False
    except Exception as e:
        print(f"  ERROR: {e}")
        return False


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for season in SEASONS:
        print(f"{season}:")
        download_fixtures(season)


if __name__ == '__main__':
    main()