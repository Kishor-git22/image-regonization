"""The 50-artwork demo (#29): the plan's final acceptance test, run by hand with the phone.

    uv run python -m artlens_ai.demo pick              # choose 50 works, write the checklist and slideshow
    open data/demo/slideshow.html                       # show them one by one on the Mac's screen
    #   scan each one with the app, in order; retry a miss at most twice, then move on
    uv run python -m artlens_ai.demo report --since "2026-12-03 11:00:00" --kpi

The works come only from our own CC0 catalog. Each is shown full screen on the Mac and
photographed with the phone, so the photos are real camera photos of a screen. The report
walks the scans in the API's activity log in order: retries of a work count once, and a
repeat of a work already recognised is ignored. It passes with at least 45 right and no
wrong match: a wrong answer costs more trust than "not sure".
"""

import argparse
import csv
import html
import random
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from artlens_ai import duplicates, index
from artlens_ai.db import connect
from artlens_ai.eval import KPI_FIELDS, append_kpi
from artlens_ai.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
CHECKLIST = ROOT / "docs" / "demo" / "checklist.csv"
RESULT = ROOT / "docs" / "demo" / "result.md"
COUNT = 50
PASS_RIGHT = 45
PASS_WRONG = 0
SEED = 29
# Mostly paintings, from both museums, with some drawings, prints and photographs.
MIX = (
    ("met", "Paintings", 15),
    ("aic", "Painting", 15),
    ("aic", "Drawing", 10),
    ("met", "Drawings", 2),
    ("met", "Prints", 3),
    ("aic", "Print", 1),
    ("met", "Photographs", 2),
    ("aic", "Photograph", 2),
)
CHECKLIST_FIELDS = ["n", "seed", "id", "title", "artist", "museum", "classification", "image_path"]
SCAN_LINE = re.compile(
    r"^(?P<at>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) event=scan result=(?P<result>[a-z_]+) "
    r"artwork=(?P<artwork>\S+) status=(?P<status>\d+) ms=(?P<ms>\d+)"
)
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
MUSEUMS = {"met": "The Met", "aic": "Art Institute of Chicago"}


@dataclass(frozen=True)
class Scan:
    at: str
    result: str
    artwork: str | None
    status: int
    ms: int


def pick(settings: Settings, seed: int = SEED) -> list[dict]:
    """Choose the demo works by MIX: indexed CC0 works with an image, the same set for a seed."""
    rng = random.Random(seed)  # noqa: S311  # nosec B311
    groups = duplicates.families(*duplicates.load_links(settings))
    chosen: list[tuple] = []
    with connect(settings) as connection:
        for source, kind, count in MIX:
            rows = connection.execute(
                """
                SELECT a.id, a.title, coalesce(ar.name, ''), a.source, a.classification, a.image_path
                FROM artworks a LEFT JOIN artists ar ON ar.id = a.artist_id
                WHERE a.source = %s AND a.classification LIKE %s AND a.image_path IS NOT NULL
                ORDER BY a.id
                """,
                (source, f"{kind}%"),
            ).fetchall()
            indexed = [row for row in rows if index.keypoint_path(settings, row[0]).exists()]
            if len(indexed) < count:
                raise SystemExit(f"only {len(indexed)} indexed {source} {kind}, need {count}")
            chosen.extend(distinct_sample(rng, indexed, count, groups, chosen))
    rng.shuffle(chosen)
    return [
        {
            "n": n,
            "seed": seed,
            "id": artwork_id,
            "title": title,
            "artist": artist,
            "museum": MUSEUMS[source],
            "classification": classification,
            "image_path": image_path,
        }
        for n, (artwork_id, title, artist, source, classification, image_path) in enumerate(chosen, start=1)
    ]


def distinct_sample(rng: random.Random, rows: list[tuple], count: int, groups: dict, taken: list[tuple]) -> list:
    """`count` rows at random, none a duplicate of another or of one already taken (row[0] is the id).

    With no duplicates it draws exactly like rng.sample, so an existing seed keeps its works."""
    seen = {groups.get(row[0], row[0]) for row in taken}
    picked = []
    for row in rng.sample(rows, count):
        while groups.get(row[0], row[0]) in seen:
            spare = [other for other in rows if groups.get(other[0], other[0]) not in seen and other not in picked]
            if not spare:
                raise SystemExit("not enough works outside the duplicate groups already chosen")
            row = rng.choice(spare)
        seen.add(groups.get(row[0], row[0]))
        picked.append(row)
    return picked


def write_checklist(items: list[dict], path: Path = CHECKLIST) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CHECKLIST_FIELDS)
        writer.writeheader()
        writer.writerows(items)


def read_checklist(path: Path = CHECKLIST) -> list[dict]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def slideshow(items: list[dict], data_dir: Path) -> str:
    """A local page that shows each work full screen; arrow keys or a click move on."""
    slides = "\n".join(
        f'<figure data-n="{item["n"]}"><img src="{html.escape((data_dir / item["image_path"]).resolve().as_uri())}" '
        f'alt="{html.escape(item["title"])}"><figcaption>{item["n"]} / {len(items)}</figcaption></figure>'
        for item in items
    )
    return f"""<!doctype html><meta charset="utf-8"><title>ArtLens demo</title>
<style>
html,body{{margin:0;height:100%;background:#000;color:#777;font:14px system-ui}}
figure{{display:none;margin:0;height:100%;place-items:center}} figure.on{{display:grid}}
img{{max-width:96vw;max-height:92vh;object-fit:contain}}
figcaption{{position:fixed;left:12px;bottom:8px}}
</style>
{slides}
<script>
const all=[...document.querySelectorAll('figure')];let i=0;
const show=k=>{{i=Math.max(0,Math.min(all.length-1,k));all.forEach((f,j)=>f.classList.toggle('on',j===i));}};
addEventListener('keydown',e=>{{if(e.key==='ArrowRight'||e.key===' ')show(i+1);if(e.key==='ArrowLeft')show(i-1);}});
addEventListener('click',()=>show(i+1));show(0);
</script>
"""


def parse_time(value: str) -> str:
    """A log time, "YYYY-MM-DD HH:MM:SS"; anything else is refused, so string order is time order."""
    try:
        return datetime.strptime(value, TIME_FORMAT).strftime(TIME_FORMAT)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f'expected "YYYY-MM-DD HH:MM:SS", got {value!r}') from error


def read_scans(log: Path, since: str, install: str, until: str | None = None) -> list[Scan]:
    """One phone's scans in the activity log from `since` to `until` (local time, as logged), in order."""
    scans = []
    for line in log.read_text(errors="replace").splitlines():
        match = SCAN_LINE.match(line)
        if not match or match["at"] < since or (until and match["at"] > until):
            continue
        if f" install={install} " not in f"{line} ":
            continue
        artwork = None if match["artwork"] == "-" else match["artwork"]
        scans.append(Scan(match["at"], match["result"], artwork, int(match["status"]), int(match["ms"])))
    return scans


def outcome(item_id: str, scan: Scan | None, groups: dict[str, str], parts: dict[str, str]) -> str:
    """right / wrong / not_sure / no_match / missing / error for one checklist item."""
    if scan is None:
        return "missing"
    if scan.status != 200:
        return "error"
    if scan.result == "match":
        return "right" if duplicates.same_work(item_id, scan.artwork, groups, parts) else "wrong"
    if scan.result == "candidates":
        return "not_sure"
    return "no_match"


def _assign(pending: list[Scan], count: int) -> list[list[Scan]]:
    """Share unanswered scans over `count` works in order: one each from the end, retries to the first."""
    if count <= 0:
        return []
    if len(pending) <= count:
        return [[scan] for scan in pending] + [[] for _ in range(count - len(pending))]
    head = len(pending) - count + 1
    return [pending[:head]] + [[scan] for scan in pending[head:]]


def walk(
    items: list[dict], scans: list[Scan], groups: dict[str, str], parts: dict[str, str]
) -> tuple[list, list, list]:
    """Walk the scans in the order the works were shown, and never give the benefit of the doubt.

    - A match to the work on screen is right, and the checklist moves on.
    - Another scan of the work just recognised is ignored (the phone scanned it twice).
    - A match to a later work, when every work skipped has a miss of its own, is only tentative: it
      counts once the next match is the work after it. Otherwise it is a wrong match.
    - Any other match, including one to a different work on the checklist, is wrong.
    Returns each work's scans, which works were right, and a note for every scan not paired one to one.
    """
    state = _Walk(items, groups, parts)
    for scan in scans:
        state.step(scan)
    state.reject_tentative()
    for offset, shared in enumerate(_assign(state.pending, len(items) - state.current)):
        state.attempts[state.current + offset].extend(shared)
    return state.attempts, state.right, sorted(state.notes, key=lambda note: note[0].at)


class _Walk:
    def __init__(self, items: list[dict], groups: dict[str, str], parts: dict[str, str]) -> None:
        self.items, self.groups, self.parts = items, groups, parts
        self.attempts: list[list[Scan]] = [[] for _ in items]
        self.right = [False] * len(items)
        self.notes: list[tuple[Scan, str]] = []
        self.pending: list[Scan] = []
        self.current = 0
        self.tentative: tuple[int, Scan, int] | None = None  # (work, its scan, misses before it)

    def step(self, scan: Scan) -> None:
        if scan.result != "match" or scan.status != 200:
            self.pending.append(scan)
            return
        candidates = [
            n
            for n, item in enumerate(self.items)
            if duplicates.same_work(item["id"], scan.artwork, self.groups, self.parts)
        ]
        if self.tentative:
            work = self.tentative[0]
            if work + 1 in candidates:
                self.confirm_tentative()
            else:
                self.reject_tentative()
        found = self.current if self.current in candidates else next(iter(candidates), None)
        if found is not None and found == self.current - 1 and self.right[found] and not self.pending:
            self.notes.append((scan, f"ignored: #{found + 1} scanned again"))
            return
        skipped = found - self.current if found is not None else -1
        if found is None or skipped < 0 or len(self.pending) < skipped:
            self.notes.append((scan, "wrong match"))
            self.pending.append(scan)
            return
        if skipped:
            self.tentative = (found, scan, len(self.pending))
            return
        self.attempts[found].extend([*self.pending, scan])
        self.right[found] = True
        self.pending, self.current = [], found + 1

    def confirm_tentative(self) -> None:
        work, scan, cut = self.tentative
        skipped = work - self.current
        self.notes.append((scan, f"moved on past {skipped} work(s) after a miss"))
        for offset, shared in enumerate(_assign(self.pending[:cut], skipped)):
            self.attempts[self.current + offset].extend(shared)
        self.attempts[work].append(scan)
        self.right[work] = True
        self.pending, self.current, self.tentative = self.pending[cut:], work + 1, None

    def reject_tentative(self) -> None:
        if not self.tentative:
            return
        _, scan, cut = self.tentative
        self.notes.append((scan, "wrong match"))
        self.pending = [*self.pending[:cut], scan, *self.pending[cut:]]
        self.tentative = None


def score(items: list[dict], scans: list[Scan], groups: dict[str, str], parts: dict[str, str] | None = None) -> dict:
    """Score the walk: one outcome per work, and the pass gate. "wrong" counts wrong scans, not works."""
    parts = parts or {}
    attempts, right, notes = walk(items, scans, groups, parts)
    rows = []
    for n, item in enumerate(items):
        tried = attempts[n]
        last = tried[-1] if tried else None
        wrong = any(scan.result == "match" and scan.status == 200 for scan in tried)  # a match not credited
        result = "right" if right[n] else "wrong" if wrong else outcome(item["id"], last, groups, parts)
        rows.append({**item, "scan": last, "tries": len(tried), "outcome": result})
    counts = {
        name: sum(row["outcome"] == name for row in rows)
        for name in ("right", "wrong", "not_sure", "no_match", "missing", "error")
    }
    counts["wrong"] = sum(note == "wrong match" for _, note in notes)
    times = sorted(scan.ms for scan in scans)
    return {
        "rows": rows,
        "counts": counts,
        "notes": notes,
        "scans": len(scans),
        "passed": counts["right"] >= PASS_RIGHT and counts["wrong"] <= PASS_WRONG and counts["missing"] == 0,
        "p50_ms": times[len(times) // 2] if times else None,
        "p95_ms": times[min(len(times) - 1, int(len(times) * 0.95))] if times else None,
    }


def leave_out(scans: list[Scan], times: list[str], reason: str) -> list[Scan]:
    """The scans without those at `times`; each time must name exactly one scan, and a reason is required."""
    if times and not reason.strip():
        raise ValueError("--exclude needs --reason, so the report says why")
    for at in times:
        found = sum(scan.at == at for scan in scans)
        if found != 1:
            raise ValueError(f"--exclude {at} matches {found} scans; it must match exactly one")
    return [scan for scan in scans if scan.at not in set(times)]


def report_markdown(scored: dict, window: dict) -> str:
    counts = scored["counts"]
    verdict = "PASSED" if scored["passed"] else "NOT PASSED"
    lines = [
        "# 50-artwork demo",
        "",
        (
            f"**{verdict}:** {counts['right']} of {len(scored['rows'])} right (need {PASS_RIGHT}), "
            f"{counts['wrong']} wrong (need {PASS_WRONG}; this counts wrong scans, not works)."
        ),
        "",
        (
            f"Not sure: {counts['not_sure']}. No match: {counts['no_match']}. "
            f"Missing: {counts['missing']}. Errors: {counts['error']}. "
            f"{scored['scans']} scans in all, retries included. "
            f"Server time over every scan: p50 {scored['p50_ms']} ms, p95 {scored['p95_ms']} ms."
        ),
        "",
        (
            f"Scans from {window['since']} to {window['until'] or 'the end of the log'}, "
            f"phone install {window['install'][:8]}…. Seed {window['seed']}, {window['indexed']} works indexed."
        ),
        "",
        "Each work was shown full screen on a Mac and photographed with the phone app. The works are",
        "CC0, and each photo is of the catalog's own reference image, so this is a best case for the",
        "camera, screen and matcher, not a test of artworks on a gallery wall.",
        "",
        "| # | Expected | Got | Tries | Outcome |",
        "|---|---|---|---|---|",
    ]
    for row in scored["rows"]:
        scan = row["scan"]
        got = "-" if scan is None else (scan.artwork or scan.result)
        lines.append(f"| {row['n']} | {row['id']} {row['title']} | {got} | {row['tries']} | {row['outcome']} |")
    if scored["notes"] or window["excluded"]:
        lines += ["", "## Scans not paired one to one", "", "| Time | Got | Note |", "|---|---|---|"]
        lines += [f"| {scan.at} | {scan.artwork or scan.result} | {note} |" for scan, note in scored["notes"]]
        lines += [f"| {at} | - | left out by the operator: {window['reason']} |" for at in window["excluded"]]
    return "\n".join(lines) + "\n"


def kpi_row(scored: dict, indexed: int, now: datetime) -> dict:
    counts, total = scored["counts"], len(scored["rows"])
    row = dict.fromkeys(KPI_FIELDS, "")
    row.update(
        at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        date=now.date().isoformat(),
        stage="Demo: 50 real photos",
        what_changed=(
            f"Phone photos of {total} CC0 catalog reference images shown on a screen, "
            f"{scored['scans']} scans with retries; best case, not a gallery (#29)"
        ),
        indexed_artworks=indexed,
        queries=total,
        recall_overall=round(counts["right"] / total, 3) if total else "",
        recall_screen=round(counts["right"] / total, 3) if total else "",
        not_sure_rate=round(counts["not_sure"] / total, 3) if total else "",
        false_matches=counts["wrong"],
        no_match_known=counts["no_match"],
        p50_ms=scored["p50_ms"] or "",
        p95_ms=scored["p95_ms"] or "",
        evidence="docs/demo/result.md",
    )
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    picker = commands.add_parser("pick", help="choose the works and write the checklist and slideshow")
    picker.add_argument("--seed", type=int, default=SEED)
    reporter = commands.add_parser("report", help="score the scans against the checklist")
    reporter.add_argument("--since", required=True, type=parse_time, help='first scan, "YYYY-MM-DD HH:MM:SS" (local)')
    reporter.add_argument("--until", type=parse_time, help="last scan, same format; default: the end of the log")
    reporter.add_argument("--install", required=True, help="the demo phone's install id")
    reporter.add_argument(
        "--exclude", action="append", default=[], type=parse_time, help="leave out the scan at this time (repeatable)"
    )
    reporter.add_argument("--reason", default="", help="why scans were left out; required with --exclude")
    reporter.add_argument("--kpi", action="store_true", help="also add the result to docs/kpi/recognition.csv")
    arguments = parser.parse_args()
    settings = Settings()

    if arguments.command == "pick":
        items = pick(settings, arguments.seed)
        write_checklist(items)
        page = settings.data_dir / "demo" / "slideshow.html"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(slideshow(items, settings.data_dir))
        print(f"{len(items)} works: {CHECKLIST} and {page}")
        return

    items = read_checklist()
    scans = read_scans(settings.data_dir / "logs" / "api.log", arguments.since, arguments.install, arguments.until)
    try:
        scans = leave_out(scans, arguments.exclude, arguments.reason)
    except ValueError as error:
        parser.error(str(error))
    scored = score(items, scans, *duplicates.load_links(settings))
    with connect(settings) as connection:
        indexed = connection.execute("SELECT count(*) FROM artworks WHERE image_path IS NOT NULL").fetchone()[0]
    window = {
        "since": arguments.since,
        "until": arguments.until,
        "install": arguments.install,
        "seed": items[0].get("seed") or "not recorded" if items else "not recorded",
        "indexed": indexed,
        "excluded": sorted(arguments.exclude),
        "reason": arguments.reason.strip(),
    }
    RESULT.write_text(report_markdown(scored, window))
    print(RESULT.read_text().split("\n\n")[1])
    if arguments.kpi:
        append_kpi(kpi_row(scored, indexed, datetime.now(UTC)))


if __name__ == "__main__":
    main()
