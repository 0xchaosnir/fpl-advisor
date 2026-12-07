# Scheduling Daily Snapshots on Windows

## Using Windows Task Scheduler (Recommended)

### 1. Create a Basic Task
1. Open **Task Scheduler** (`taskschd.msc`)
2. Click **Create Basic Task** on the right
3. Name: `FPL Advisor Daily Snapshot`
4. Description: `Capture point-in-time FPL player data for backtesting`
5. Trigger: **Daily** at a time when FPL data is stable (e.g., 06:00 UTC / 02:00 EDT / 01:00 EST)
6. Action: **Start a Program**

### 2. Configure Action
- **Program/script**: `C:\Users\<your-user>\.local\bin\uv.exe` (or full path to uv)
  - Find with: `where uv`
- **Arguments**: `run --project D:\fpl\advisor python scripts/snapshot_job.py`
- **Start in**: `D:\fpl\advisor`

### 3. Additional Settings
- ✅ Run whether user is logged on or not
- ✅ Run with highest privileges
- Conditions: Uncheck "Start only if network available" (it will retry)
- Settings: 
  - ✅ Allow task to be run on demand
  - ✅ Stop if runs longer than: 30 minutes
  - If already running: **Do not start a new instance**

## Using Cron (WSL/Linux)

```bash
# Edit crontab
crontab -e

# Run daily at 6 AM UTC
0 6 * * * cd /mnt/d/fpl/advisor && /home/user/.local/bin/uv run --project /mnt/d/fpl/advisor python scripts/snapshot_job.py >> /mnt/d/fpl/advisor/logs/snapshot.log 2>&1
```

## Using Python Schedule Library (Alternative)

Create a simple daemon:

```python
# scripts/snapshot_daemon.py
import schedule
import time
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).parent.parent

def run_snapshot():
    result = subprocess.run([
        sys.executable, "-m", "uv", "run", "--project", str(BASE),
        "python", "scripts/snapshot_job.py"
    ], capture_output=True, text=True, cwd=BASE)
    print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)

# Schedule daily at 6 AM
schedule.every().day.at("06:00").do(run_snapshot)

print("Snapshot daemon running...")
while True:
    schedule.run_pending()
    time.sleep(60)
```

Run with: `uv run python scripts/snapshot_daemon.py`

## Verification

After first run, verify snapshots exist:

```bash
uv run python -c "
from fpl_advisor.data.db import Database
from fpl_advisor.paths import get_paths
db = Database(get_paths().db_file)
result = db.fetchone('SELECT MAX(ts) as ts, COUNT(*) as cnt FROM snapshots')
print(f'Latest: {result[\"ts\"]}, Players: {result[\"cnt\"]}')
"
```

## Notes

- Snapshots are idempotent - running multiple times for same timestamp is safe
- The snapshot job requires the database to be populated first (`fpl fetch`)
- Best to run after FPL data updates (typically 1-2 hours after GW deadline)
- Logs are written to stdout/stderr - redirect to file if needed
- For production, consider adding a file lock to prevent concurrent runs