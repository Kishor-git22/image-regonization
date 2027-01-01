"""Record how fast scans are, for every test and iteration, in docs/kpi/speed.csv.

    # live scans from a phone, read from the API's activity log
    uv run python -m artlens_ai.speed phone --since "2026-12-07 11:14" --label "Hands-free slideshow"

`artlens_ai.eval --kpi` adds its own row (source "eval"). The daily KPI job charts every row.
Only timings, results and the stage names are kept: never keys, install ids, IPs or device names.
"""

import argparse
import csv
import re
from datetime import UTC, datetime
from pathlib import Path

from artlens_ai import send_result
from artlens_ai.settings import Settings

SPEED_FILE = Path(__file__).resolve().parents[2] / "docs" / "kpi" / "speed.csv"
SPEED_FIELDS = [
    "at", "date", "source", "what_changed", "ref", "scans", "matched",
    "match_p50_ms", "match_p95_ms", "miss_p50_ms", "miss_p95_ms", "all_p50_ms", "all_p95_ms",
    "stages_p50", "evidence",
]  # fmt: skip
SOURCES = ("phone", "eval", "demo", "side-by-side")
# One scan in the API's activity log, as written by artlens_api.activity.
SCAN_LINE = re.compile(
    r"^(?P<at>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) event=scan result=(?P<result>[a-z_]+) \S+ "
    r"status=200 ms=(?P<ms>\d+)(?: stages=(?P<stages>[a-z]+:\d+(?:,[a-z]+:\d+)*))?"
)
# The order a scan runs its stages in; see artlens_ai.timing.
STAGE_ORDER = (
    "decode",
    "measure",
    "fingerprint",
    "phash",
    "words",
    "load",
    "prefilter",
    "verify",
    "crops",
    "light",
    "lowres",
    "steep",
)


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile, the same rule as the evaluation report."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))]


def parse_scan(line: str) -> dict | None:
    """One successful scan from an activity log line, or None for anything else."""
    found = SCAN_LINE.match(line)
    if not found:
        return None
    stages = {}
    for part in (found["stages"] or "").split(","):
        if part:
            name, _, value = part.partition(":")
            stages[name] = int(value)
    return {
        "at": found["at"],
        "matched": found["result"] == "match",
        "ms": int(found["ms"]),
        "stages": stages,
    }


def read_scans(path: Path, since: str, until: str | None = None) -> list[dict]:
    """Scans logged from `since` up to `until` (inclusive, "YYYY-MM-DD HH:MM[:SS]")."""
    end = until or "9999"
    scans = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            scan = parse_scan(line)
            if scan and since <= scan["at"] and scan["at"][: len(end)] <= end:
                scans.append(scan)
    return scans


def _rounded(value: float | None) -> str:
    return "" if value is None else str(round(value))


def stage_medians(scans: list[dict]) -> str:
    """Median ms of each stage over the scans that ran it, in run order: "fingerprint:81,words:75"."""
    times: dict[str, list[int]] = {}
    for scan in scans:
        for name, value in scan["stages"].items():
            times.setdefault(name, []).append(value)
    return ",".join(f"{name}:{round(percentile(times[name], 0.5))}" for name in ordered(times))


def ordered(names: "object") -> list[str]:
    """Stage names in the order a scan runs them; unknown ones last, alphabetically."""
    names = list(names)
    known = [name for name in STAGE_ORDER if name in names]
    return known + sorted(set(names) - set(known))


def summarise(scans: list[dict]) -> dict:
    """The timing columns of a speed row, from scans with `matched`, `ms` and `stages`."""
    matched = [s["ms"] for s in scans if s["matched"]]
    missed = [s["ms"] for s in scans if not s["matched"]]
    every = [s["ms"] for s in scans]
    return {
        "scans": str(len(scans)),
        "matched": str(len(matched)),
        "match_p50_ms": _rounded(percentile(matched, 0.5)),
        "match_p95_ms": _rounded(percentile(matched, 0.95)),
        "miss_p50_ms": _rounded(percentile(missed, 0.5)),
        "miss_p95_ms": _rounded(percentile(missed, 0.95)),
        "all_p50_ms": _rounded(percentile(every, 0.5)),
        "all_p95_ms": _rounded(percentile(every, 0.95)),
        "stages_p50": stage_medians(scans),
    }


def session_time(scans: list[dict]) -> datetime | None:
    """When the last logged scan happened, in UTC. The activity log writes this machine's local time."""
    stamps = [s["at"] for s in scans if s.get("at")]
    if not stamps:
        return None
    return datetime.strptime(max(stamps), "%Y-%m-%d %H:%M:%S").astimezone().astimezone(UTC)


def row(
    source: str, what_changed: str, scans: list[dict], ref: str = "", evidence: str = "", now: datetime | None = None
) -> dict:
    if source not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    if not scans:
        raise ValueError("no scans to record")
    now = now or session_time(scans) or datetime.now(UTC)
    return {
        "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date": now.date().isoformat(),
        "source": source,
        "what_changed": what_changed,
        "ref": ref,
        **summarise(scans),
        "evidence": evidence,
    }


def append(new: dict, path: Path = SPEED_FILE) -> None:
    """Add a row, writing the header first if the file is new."""
    fresh = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SPEED_FIELDS, extrasaction="ignore")
        if fresh:
            writer.writeheader()
        writer.writerow(new)


def dashboard_result(new: dict) -> dict:
    """What the dashboard shows of a phone session before it is merged (#434): figures only, no names."""
    return {
        "kind": "test",
        "source": "phone",
        "at": new["at"],
        "scans": int(new["scans"]),
        "p50_ms": float(new["all_p50_ms"]),
        "p95_ms": float(new["all_p95_ms"]),
    }


def report(new: dict) -> str:
    def cell(name: str) -> str:
        return f"{new[name]} ms" if new[name] else "—"

    return "\n".join(
        [
            f"{new['source']}: {new['what_changed']}  ({new['scans']} scans, {new['matched']} matched)",
            f"  matched  p50 {cell('match_p50_ms')}  p95 {cell('match_p95_ms')}",
            f"  missed   p50 {cell('miss_p50_ms')}  p95 {cell('miss_p95_ms')}",
            f"  all      p50 {cell('all_p50_ms')}  p95 {cell('all_p95_ms')}",
            f"  stages (median ms): {new['stages_p50'] or '—'}",
        ]
    )


def log_time(text: str) -> str:
    """A --since/--until value as the log writes it, so comparing the text compares the times."""
    for layout in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            # Same precision as given: "--until 11:16" still takes the scans at 11:16:08.
            return datetime.strptime(text, layout).strftime(layout)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f'expected "YYYY-MM-DD HH:MM", got {text!r}')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    phone = commands.add_parser("phone", help="record live scans from the API's activity log")
    phone.add_argument("--since", required=True, type=log_time, help='first scan to count, "YYYY-MM-DD HH:MM"')
    phone.add_argument(
        "--until", type=log_time, help='last scan to count, "YYYY-MM-DD HH:MM" (default: the end of the log)'
    )
    phone.add_argument("--label", required=True, help="what was tested, for the KPI report")
    phone.add_argument("--ref", default="", help="the PR, issue or commit this measures, e.g. #236")
    phone.add_argument("--log", type=Path, help="the activity log (default: data/logs/api.log)")
    phone.add_argument("--dry-run", action="store_true", help="print the row without adding it")
    arguments = parser.parse_args(argv)

    log = arguments.log or Settings().data_dir / "logs" / "api.log"
    scans = read_scans(log, arguments.since, arguments.until)
    if not scans:
        parser.error(f"no scans in {log} from {arguments.since}")
    window = f"{arguments.since} to {arguments.until or 'end'}, local time"
    new = row("phone", arguments.label, scans, arguments.ref, f"activity log {log.name}, {window}")
    print(report(new))
    if not arguments.dry_run:
        append(new)
        print(f"added to {SPEED_FILE}")
        send_result.send(lambda: dashboard_result(new))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
