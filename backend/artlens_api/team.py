"""What the read-only team endpoints (#304) show, read from the activity log (data/logs/api.log*).

Only allow-listed fields leave this module: never the IP address or the phone's model, and the
install id is cut to its first 8 characters (enough to follow one phone, not to be one). Reading
is bounded: at most the log and its backups (activity.LOG_BACKUPS), and lines that do not look
like the activity log's are skipped.
"""

import re
import statistics
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from artlens_api import activity

LINE = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.+)")
FIELD = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')
TIMES = re.compile(r"(\w+):(\d+)")
INSTALL_SHOWN = 8
MAX_ROWS = 500
# Parsed lines are reused while no log file changed, and for at most CACHE_SECONDS, so a busy
# dashboard does not re-read ~20 MB of log on every request.
CACHE_SECONDS = 5
_cache: dict = {"stamp": None, "until": 0.0, "entries": []}
_cache_lock = threading.Lock()
WINDOWS = {"24h": timedelta(hours=24), "7d": timedelta(days=7)}


def log_files(data_dir: Path) -> list[Path]:
    """The activity log and its backups, oldest first."""
    base = data_dir / activity.LOG_FILE
    backups = [base.with_name(f"{base.name}.{n}") for n in range(activity.LOG_BACKUPS, 0, -1)]
    return [path for path in [*backups, base] if path.is_file()]


def parse(line: str) -> dict | None:
    """One activity log line as {"at": datetime, field: value}, or None if it is not one."""
    match = LINE.fullmatch(line.rstrip("\n"))
    if not match:
        return None
    try:
        at = datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    fields = {m[1]: m[2] if m[2] is not None else m[3] for m in FIELD.finditer(match[2])}
    if not fields:
        return None
    return {"at": at, **fields}


def _stamp(files: list[Path]) -> tuple:
    stamp = []
    for path in files:
        try:
            info = path.stat()
        except OSError:
            continue
        stamp.append((str(path), info.st_mtime_ns, info.st_size))
    return tuple(stamp)


def entries(data_dir: Path) -> list[dict]:
    """Every activity log line, oldest first. A file that rotates away mid-read is skipped."""
    files = log_files(data_dir)
    stamp, now = _stamp(files), time.monotonic()
    with _cache_lock:
        if _cache["stamp"] == stamp and _cache["until"] > now:
            return _cache["entries"]
        found = []
        for path in files:
            try:
                with path.open(encoding="utf-8", errors="replace") as handle:
                    found += [entry for entry in map(parse, handle) if entry is not None]
            except OSError:
                continue
        _cache.update(stamp=stamp, until=now + CACHE_SECONDS, entries=found)
        return found


def clear_cache() -> None:
    with _cache_lock:
        _cache.update(stamp=None, until=0.0, entries=[])


def _int(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None


def _install(value: str | None) -> str | None:
    return value[:INSTALL_SHOWN] if value and value != "unknown" else None


def _kind(entry: dict) -> str:
    return entry.get("path", "other") if entry["event"] == "error" else entry["event"]


def _requests(log: list[dict]) -> list[dict]:
    """The app's request lines: not the device=new announcements, and not the team dashboard's
    own reads (event or path "team"), so they never count as calls or active installs."""
    return [entry for entry in log if "event" in entry and _kind(entry) != "team"]


def scans(
    log: list[dict],
    since: date | None = None,
    until: date | None = None,
    result: str | None = None,
    app: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """Scans, newest first: matched, unmatched and failed ones, with the allowed fields only."""
    rows = []
    for entry in reversed(_requests(log)):
        if _kind(entry) != "scan":
            continue
        outcome = entry.get("result", "error") if entry["event"] == "scan" else "error"
        day = entry["at"].date()
        if (since and day < since) or (until and day > until) or (result and outcome != result):
            continue
        if app and entry.get("app") != app:
            continue
        rows.append(
            {
                "at": entry["at"].isoformat(),
                "result": outcome,
                "artwork": entry.get("artwork") if entry.get("artwork") not in (None, "-") else None,
                "reason": entry.get("reason"),
                "status": _int(entry.get("status")),
                "ms": _int(entry.get("ms")),
                "stages": entry.get("stages") if entry.get("stages") not in (None, "-") else None,
                # Which path answered (#269), e.g. artlens_fast; absent in lines logged before it.
                "route": entry.get("route") if entry.get("route") not in (None, "-") else None,
                "app": entry.get("app") if entry.get("app") != "unknown" else None,
                "install": _install(entry.get("install")),
            }
        )
        if len(rows) >= min(limit, MAX_ROWS):
            break
    return rows


def percentile(values: list[int], share: float) -> int | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return round(statistics.quantiles(values, n=100, method="inclusive")[round(share * 100) - 1])


def _longest(times: str | None) -> tuple[str, int] | tuple[None, None]:
    """The longest entry of a "body:120,match:190" log field and its ms; (None, None) without one."""
    found = [(name, int(ms)) for name, ms in TIMES.findall(times or "")]
    return max(found, key=lambda entry: entry[1], default=(None, None))


def slowest(log: list[dict], window: str, now: datetime, limit: int = 10) -> list[dict]:
    """The scans that took longest in the window, slowest first, with where most of the time went.

    `part` is the longest part of the whole request (see activity.py), and `stage` the longest step of
    the matching; a step can include others. Failed scans are left out: they have no such times.
    """
    start = now - WINDOWS[window]
    timed = [
        (ms, entry)
        for entry in log
        if entry.get("event") == "scan" and entry["at"] >= start and (ms := _int(entry.get("ms"))) is not None
    ]
    timed.sort(key=lambda scan: (scan[0], scan[1]["at"]), reverse=True)
    rows = []
    for ms, entry in timed[: min(limit, MAX_ROWS)]:
        part, part_ms = _longest(entry.get("parts"))
        stage, stage_ms = _longest(entry.get("stages"))
        rows.append(
            {
                "at": entry["at"].isoformat(),
                "ms": ms,
                "part": part,
                "part_ms": part_ms,
                "stage": stage,
                "stage_ms": stage_ms,
                "result": entry.get("result"),
                "artwork": entry.get("artwork") if entry.get("artwork") != "-" else None,
                "app": entry.get("app") if entry.get("app") != "unknown" else None,
                "install": _install(entry.get("install")),
            }
        )
    return rows


def _route_label(route: str | None) -> str | None:
    """The path that answered, for counting (#269): the "nearest from ..." note is dropped, so
    "vector, nearest from vector+light" counts as "vector". A retry that answered keeps its own
    label (vector+light). None for lines logged before routes."""
    if route in (None, "-"):
        return None
    return route.split(",")[0].strip() or None


def calls(log: list[dict], window: str, now: datetime) -> list[dict]:
    """Per kind of request (scan, image, other) in the window: calls, errors by reason, p50/p95 ms,
    and for scans how many each path answered (successful scans only: a failed one has no route)."""
    start = now - WINDOWS[window]
    kinds: dict[str, dict] = {}
    for entry in _requests(log):
        if entry["at"] < start:
            continue
        kind = kinds.setdefault(_kind(entry), {"calls": 0, "errors": {}, "ms": [], "routes": {}})
        kind["calls"] += 1
        label = _route_label(entry.get("route"))
        if label:
            kind["routes"][label] = kind["routes"].get(label, 0) + 1
        if entry["event"] == "error":
            reason = entry.get("reason", "server error")
            kind["errors"][reason] = kind["errors"].get(reason, 0) + 1
        ms = _int(entry.get("ms"))
        if ms is not None:
            kind["ms"].append(ms)
    return [
        {
            "endpoint": name,
            "calls": data["calls"],
            "errors": sum(data["errors"].values()),
            "errors_by_reason": dict(sorted(data["errors"].items())),
            "p50_ms": percentile(data["ms"], 0.5),
            "p95_ms": percentile(data["ms"], 0.95),
            "routes": dict(sorted(data["routes"].items())),
        }
        for name, data in sorted(kinds.items())
    ]


def devices(log: list[dict], now: datetime, days: int = 30) -> dict:
    """New installs per day for the last `days` days, and installs seen in the last 24 h and 7 d.

    The API announces a device (device=new) the first time each process sees it, so the same
    install is announced again after a restart or by another worker. Each install is counted
    once, on its earliest announcement in the log."""
    first_day = (now - timedelta(days=days - 1)).date()
    per_day = {first_day + timedelta(days=n): 0 for n in range(days)}
    first_seen: dict[str, date] = {}
    for entry in log:  # oldest first
        install = entry.get("install")
        if entry.get("device") == "new" and _install(install) and install not in first_seen:
            first_seen[install] = entry["at"].date()
    for day in first_seen.values():
        if day in per_day:
            per_day[day] += 1

    def active(since: datetime) -> int:
        return len({_install(e.get("install")) for e in _requests(log) if e["at"] >= since} - {None})

    return {
        "new_installs": [{"date": day.isoformat(), "count": count} for day, count in per_day.items()],
        "active_24h": active(now - WINDOWS["24h"]),
        "active_7d": active(now - WINDOWS["7d"]),
    }
