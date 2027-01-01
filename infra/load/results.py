"""Turn what infra/load/run.sh saved into the tables of docs/load-tests.md (#536). Standard library only,
and no newer Python than 3.9.

    results.py load LOG "1 2 4" SECONDS [stopped]   scan times and errors for each step;
                                            the first one is the warm-up
    results.py quiet LOG SINCE SECONDS      exit 0 if scans went well for so long, up to now
    results.py failures FOLDER              recovery and lost data for each deleted part
    results.py lost BEFORE AFTER            what is missing in the second count
    results.py ready BOOT                   seconds from the start of the server to each part being ready
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

# A step is "slow" when its p95 is this many times the first step's, more than this share of its scans
# failed, or fewer than this share of them could be sent.
SLOWER, FAILED, SENT = 2, 0.01, 0.95


class Scan(NamedTuple):
    step: int
    started: float
    ms: int
    status: int
    result: str

    @property
    def ended(self) -> float:
        return self.started + self.ms / 1000


def scans(log: Path) -> list[Scan]:
    found = []
    for line in log.read_text(errors="replace").splitlines():
        parts = line.split()
        # A pod that is stopped can leave half a line.
        if len(parts) == 6 and parts[0] == "SCAN" and all(part.isdecimal() for part in parts[1:5]):
            found.append(Scan(int(parts[1]), int(parts[2]) / 1000, int(parts[3]), int(parts[4]), parts[5]))
    return found


def percentile(values: list[int], share: float) -> int | None:
    return sorted(values)[min(len(values) - 1, int(len(values) * share))] if values else None


def errors(failed: list[Scan]) -> str:
    """How many, and which HTTP status each had. 0 is no answer at all."""
    kinds = ", ".join(f"{count}x {status}" for status, count in sorted(Counter(s.status for s in failed).items()))
    return f"{len(failed)} ({kinds})" if failed else "0"


def load(log: Path, rates: list[float], seconds: int, stopped: bool = False) -> str:
    lines = ["| Scans a second | Sent | p50 | p95 | Errors | Matched |", "|--:|--:|--:|--:|--:|--:|"]
    all_scans, first, slow = scans(log), None, None
    last = max((scan.step for scan in all_scans), default=0)
    for number, rate in enumerate(rates):
        step = [scan for scan in all_scans if scan.step == number]
        if not step:
            lines.append(f"| {rate:g} | not reached | | | | |")
            continue
        good = [scan for scan in step if scan.status == 200]
        name = f"{rate:g}" if number else f"{rate:g} (warm-up)"
        p50, p95 = (percentile([scan.ms for scan in good], share) for share in (0.5, 0.95))
        if number:
            first = first or p95
        planned = round(rate * seconds)
        bad = [scan for scan in step if scan.status != 200]
        # A step that was cut off has too few scans for that reason, and not because it was slow.
        too_few = len(step) < SENT * planned and not (stopped and number == last)
        if (
            number
            and slow is None
            and (p95 is None or p95 > SLOWER * first or len(bad) > FAILED * len(step) or too_few)
        ):
            slow = rate
        matched = f"{sum(scan.result == 'match' for scan in good) / len(good):.0%}" if good else "-"
        times = f"{p50} ms | {p95} ms" if good else "- | -"
        lines.append(f"| {name} | {len(step)} of {planned} | {times} | {errors(bad)} | {matched} |")
    found = f"at {slow:g} scans a second" if slow else "not reached in this test"
    return "\n".join([*lines, "", f"**Slows down:** {found}."])


def quiet(log: Path, since: int, seconds: int) -> bool:
    """Whether the newest scans were all answered, at least five, over at least `seconds`, after `since`."""
    found = scans(log)
    start = max([since, *(scan.ended for scan in found if scan.status != 200)])
    good = [scan.ended for scan in found if scan.status == 200 and scan.started >= start]
    return len(good) >= 5 and max(good) - start >= seconds


def lost(before: Path, after: Path) -> str:
    def counts(path: Path) -> dict[str, int]:
        return {name: int(count) for name, count in (line.rsplit(" ", 1) for line in path.read_text().splitlines())}

    old, new = counts(before), counts(after)
    missing = [f"{name}: {count} -> {new.get(name, 0)}" for name, count in old.items() if new.get(name, 0) < count]
    return "; ".join(missing) or "none"


def failures(folder: Path) -> str:
    lines = [
        "| Deleted | New pod ready | Scans work again | Failed scans | Lost data |",
        "|---|--:|--:|--:|---|",
    ]
    deleted = [line.split() for line in (folder / "failures.txt").read_text().splitlines()]
    all_scans = scans(folder / "failures.log")
    for number, (part, at, ready, works_again) in enumerate(deleted):
        since = int(at)
        until = int(deleted[number + 1][1]) if number + 1 < len(deleted) else float("inf")
        bad = [scan for scan in all_scans if scan.status != 200 and since <= scan.ended < until]
        if ready == "never":
            lines.append(f"| {part} | never | never | {errors(bad)} | not counted |")
            continue
        if works_again == "no":
            lines.append(f"| {part} | {int(ready) - since} s | never | {errors(bad)} | not counted |")
            continue
        works = f"{max(scan.ended for scan in bad) - since:.0f} s" if bad else "never stopped"
        gone = lost(folder / "counts-before.txt", folder / f"counts-{part}.txt")
        lines.append(f"| {part} | {int(ready) - since} s | {works} | {errors(bad)} | {gone} |")
    return "\n".join(lines)


def ready(boot: int, pods: str) -> str | None:
    """`pods` has lines of: part, ready (True or False), since when. None while a part is not ready yet."""
    times: dict[str, int] = {}
    for line in pods.splitlines():
        part, is_ready, since = (*line.split(), "", "")[:3]
        # Right after a restart the cluster still shows what it knew before.
        if is_ready != "True":
            continue
        after = int(datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()) - boot
        if after >= 0:
            times[part] = min(after, times.get(part, after))
    if set(times) != {"api", "postgres", "qdrant", "valkey"}:
        return None
    return "\n".join(f"| {part} ready | {after} s |" for part, after in sorted(times.items()))


def main() -> None:
    command, *rest = sys.argv[1:] or [""]
    if command == "load" and len(rest) in (3, 4):
        print(load(Path(rest[0]), [float(rate) for rate in rest[1].split()], int(rest[2]), rest[3:] == ["stopped"]))
    elif command == "quiet" and len(rest) == 3:
        sys.exit(0 if quiet(Path(rest[0]), int(rest[1]), int(rest[2])) else 1)
    elif command == "failures" and len(rest) == 1:
        print(failures(Path(rest[0])))
    elif command == "lost" and len(rest) == 2:
        print(lost(Path(rest[0]), Path(rest[1])))
    elif command == "ready" and len(rest) == 1:
        rows = ready(int(rest[0]), sys.stdin.read())
        if rows is None:
            sys.exit(1)
        print(rows)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
