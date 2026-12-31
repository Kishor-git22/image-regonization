"""Today's totals for the public dashboard (#430), and whether recent scans go well (#374), read from
the activity log.

Totals only: no artwork, phone, address, time of a scan or reason for an error leaves this module.
Only the lines asked for are read closely, so a refresh stays cheap next to the scans being served.
"""

import re
from collections import deque
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from artlens_api import team
from artlens_api.config import Settings

# With fewer scans than this, one scan would swing the rate and the times (and could be told apart).
MIN_SCANS = 20


# Matched on the raw line instead of team.parse, which is far slower: a flood of refused calls can
# fill the log, and this process also serves the scans. activity.clean keeps "=" out of every value a
# phone sends, so a header can't imitate these fields.
SCAN = re.compile(r" event=scan result=(\w+) .*? ms=(\d+) ")
UPLOAD = re.compile(r" parts=(?:\S*,)?body:(\d+)")
# The newest scans that say how scans go now: enough to judge, few enough that it recovers after a fix.
JUDGED_SCANS = 50


def _lines_since(data_dir: Path, start: datetime) -> Iterator[str]:
    """The log lines from `start` on (server time, as in the log), oldest first."""
    since = start.strftime("%Y-%m-%d %H:%M:%S")
    for path in team.log_files(data_dir):
        try:
            if path.stat().st_mtime < start.timestamp():
                continue
            with path.open(encoding="utf-8", errors="replace") as handle:
                yield from (line for line in handle if since <= line[:19] < ":")  # ":" comes after every digit
        except OSError:  # rotated away mid-read
            continue


def today(data_dir: Path, now: datetime) -> dict:
    """Scans answered since midnight, how many matched, their p50/p95 time, and scans that failed.

    A failed scan is one from a caller with a valid key, or a server error. Anything else refused
    before the key was accepted is left out: anyone can send those, and they are not scans. If the log
    fills up within a day (activity.LOG_BACKUPS), the day's oldest scans drop out of the totals."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    times, matched, errors = [], 0, 0
    for line in _lines_since(data_dir, start):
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


def scans_go_well(data_dir: Path, now: datetime, settings: Settings) -> bool:
    """False when too many of the newest scans found no match, or the server took too long for them.

    A miss is a scan without one sure match, as in today(), or one the server itself failed. The time is
    the server's own, without the photo's upload, as in the SlowScans alert (infra/metrics/alerts.yml).
    Too few scans to judge count as well: a quiet day is not a fault."""
    missed: deque[bool] = deque(maxlen=JUDGED_SCANS)
    times: deque[int] = deque(maxlen=JUDGED_SCANS)
    for line in _lines_since(data_dir, now - timedelta(hours=settings.scan_alert_hours)):
        if " event=error " in line:
            if " path=scan " in line and " status=5" in line:
                missed.append(True)
        elif found := SCAN.search(line):
            upload = UPLOAD.search(line)
            missed.append(found[1] != "match")
            times.append(int(found[2]) - (int(upload[1]) if upload else 0))
    least = settings.scan_alert_min_scans
    if len(missed) >= least and sum(missed) / len(missed) > settings.scan_alert_miss_rate:
        return False
    return len(times) < least or (team.percentile(list(times), 0.95) or 0) <= settings.scan_alert_p95_ms
