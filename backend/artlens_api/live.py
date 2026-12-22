"""Today's totals for the public dashboard (#430), read from the activity log.

Totals only: no artwork, phone, address, time of a scan or reason for an error leaves this module.
Only today's lines are read closely, so a refresh stays cheap next to the scans being served.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from artlens_api import team

# With fewer scans than this, one scan would swing the rate and the times (and could be told apart).
MIN_SCANS = 20


# Matched on the raw line instead of team.parse, which is far slower: a flood of refused calls can
# fill the log, and this process also serves the scans. activity.clean keeps "=" out of every value a
# phone sends, so a header can't imitate these fields.
SCAN = re.compile(r" event=scan result=(\w+) .*? ms=(\d+) ")


def _lines_on(data_dir: Path, start: datetime) -> Iterator[str]:
    """The log lines of the day that begins at `start` (server time, as in the log)."""
    day = start.strftime("%Y-%m-%d ")
    for path in team.log_files(data_dir):
        try:
            if path.stat().st_mtime < start.timestamp():
                continue
            with path.open(encoding="utf-8", errors="replace") as handle:
                yield from (line for line in handle if line.startswith(day))
        except OSError:  # rotated away mid-read
            continue


def today(data_dir: Path, now: datetime) -> dict:
    """Scans answered since midnight, how many matched, their p50/p95 time, and scans that failed.

    A failed scan is one from a caller with a valid key, or a server error. Anything else refused
    before the key was accepted is left out: anyone can send those, and they are not scans. If the log
    fills up within a day (activity.LOG_BACKUPS), the day's oldest scans drop out of the totals."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    times, matched, errors = [], 0, 0
    for line in _lines_on(data_dir, start):
        if " event=error " in line:
            errors += " path=scan " in line and (" key=ok " in line or " status=5" in line)
        elif found := SCAN.search(line):
            matched += found[1] == "match"
            times.append(int(found[2]))
    scans = len(times)
    enough = scans >= MIN_SCANS
    return {
        "since": start.astimezone(UTC).isoformat(),
        "updated_at": now.astimezone(UTC).isoformat(timespec="seconds"),
        "scans": scans,
        "errors": errors,
        "match_rate": round(matched / scans, 3) if enough else None,
        "p50_ms": team.percentile(times, 0.5) if enough else None,
        "p95_ms": team.percentile(times, 0.95) if enough else None,
        "min_scans": MIN_SCANS,
    }
