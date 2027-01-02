"""Turn every GlitchTip error into a GitHub issue with a fix-by time, and close the loop (#328).

Run by .github/workflows/error-issues.yml every hour. For each unresolved error in GlitchTip:

- no GitHub issue yet: open one, with the first and last time, the number of events and a fix-by time;
- an open issue: update the last time, the count and the event times;
- past the fix-by time: add the "overdue" label and one comment;
- the issue was closed (the fix was merged): mark the error resolved in GlitchTip;
- it happened again more than an hour after that, or a person opened the issue again: track it again. The
  fix-by time stays if it is still ahead; otherwise there is a new one.

One error that fails is skipped until the next run; the others are still handled, and the run fails.

This repository is public, so an issue holds the error's type, its part (server, website, app) and times,
and a link. The message, the page and the stack trace stay in GlitchTip.

Run by hand with CHECK_FIELDS set to a part, it does none of this. It checks that the newest test error of that
part holds only the allowed fields (report_fields.py).

GLITCHTIP_TOKEN needs the scopes event:read and event:write. Without it nothing runs.
"""

import json
import os
import re
import subprocess  # nosec B404
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import report_fields

SITE = "https://app.glitchtip.com"
ORG = "art-lens"
API = f"{SITE}/api/0/organizations/{ORG}/issues/"
LABEL = "glitchtip"
OVERDUE = "overdue"
LABELS = {
    LABEL: ("b60205", "An error reported by GlitchTip; opened and tracked automatically"),
    OVERDUE: ("d93f0b", "Past its fix-by time"),
}
# GlitchTip project platform: shown name, area label, hours to fix it.
PARTS = {
    "python": ("Server", "area: api", 24),
    "javascript": ("Website", "area: app", 72),
    "react-native": ("Phone app", "area: app", 72),
}
OTHER_PART = ("Other", "area: infra", 72)
# The documented one-time checks (docs/error-tracking.md): resolved at once, no issue.
TEST_ERRORS = ("ArtLens API test error", "ArtLens website test", "ArtLens app test")
BOT = "github-actions[bot]"
# For each part, so made-up errors sent with the website's public key never hold up a server error.
MAX_NEW = 5  # a run
MAX_OPEN = 20
MAX_PAGES = 10  # of 100 errors
MAX_TIMES = 20
MAX_BYTES = 20_000_000  # of one answer; a longer one is cut off and can't be read
GRACE = timedelta(hours=1)  # an old page still open in a browser can fail once more after the fix
INDIA = timezone(timedelta(hours=5, minutes=30))
# "done": this script has seen the issue closed. Open and done means a person opened it again.
MARKER = re.compile(r"<!-- glitchtip:(\d{1,20}) due:(\S{1,40})( done)? -->")
DUE_ROW = re.compile(r"^\| \*\*Fix by\*\* \|.*$", re.M)
PART_ROW = re.compile(r"^\| Part \| ([A-Za-z ]+) \|", re.M)
NEXT_PAGE = re.compile(r'rel="next"; results="true"; cursor="([^"]{1,200})"')
TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_.$]{0,59}")  # Java writes Outer$Inner


class SyncError(Exception):
    """A plain message for the run's log. Never holds the token."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the token to another address, so none is followed."""

    def redirect_request(self, *_args):
        return None


class GlitchTip:
    def __init__(self, token: str):
        self._token = token
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._next = None

    def _call(self, url: str, method: str = "GET", body: dict | None = None):
        request = urllib.request.Request(  # noqa: S310 - always SITE, https
            url,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=30) as reply:
                self._next = NEXT_PAGE.search(reply.headers.get("Link") or "")
                return json.loads(reply.read(MAX_BYTES))
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            hint = "; check GLITCHTIP_TOKEN and its scopes" if error.code in (401, 403) else ""
            raise SyncError(f"GlitchTip answered {error.code}{hint}") from None
        except (urllib.error.URLError, TimeoutError, ValueError, RecursionError) as error:
            raise SyncError(f"GlitchTip could not be read: {type(error).__name__}") from None

    def unresolved(self) -> list[dict]:
        found, query = [], {"query": "is:unresolved", "limit": 100}
        for _ in range(MAX_PAGES):
            page = self._call(f"{API}?{urllib.parse.urlencode(query)}")
            if page is None:
                raise SyncError(f"GlitchTip has no organization {ORG}, or the token can't see it")
            found += page
            if self._next is None:
                return found
            query["cursor"] = self._next[1]
        print(f"::warning::GlitchTip has more than {len(found)} open errors; the ones seen longest ago were not read.")
        return found

    def issue(self, number: str) -> dict | None:
        return self._call(f"{API}{int(number)}/")

    def newest_test(self, platform: str, text: str) -> str | None:
        """The number of the test error seen last, resolved or not: without "is:", GlitchTip searches them all."""
        query = urllib.parse.urlencode({"query": f"{text}*", "limit": 100})
        page = self._call(f"{API}?{query}")
        if page is None:
            raise SyncError(f"GlitchTip has no organization {ORG}, or the token can't see it")
        tests = [
            error
            for error in page
            if error["project"]["platform"] == platform and error["title"].split(": ", 1)[-1] == text
        ]
        return str(int(max(tests, key=lambda error: when(error["lastSeen"]))["id"])) if tests else None

    def newest_event(self, number: str) -> dict | None:
        return self._call(f"{API}{int(number)}/events/latest/")

    def event_times(self, number: str) -> list[datetime]:
        # Only this list says date_created: GlitchTip 7.0.3 leaves out by_alias here. Its other answers say dateCreated.
        events = self._call(f"{API}{int(number)}/events/?limit={MAX_TIMES}") or []
        times = (event["date_created"] if "date_created" in event else event["dateCreated"] for event in events)
        return sorted((when(time) for time in times), reverse=True)[:MAX_TIMES]

    def set_status(self, number: str, status: str) -> None:
        if self._call(f"{API}{int(number)}/", "PUT", {"status": status}) is None:
            print(f"GlitchTip error {number} is gone; nothing to mark {status}")


class GitHub:
    def __init__(self, repo: str):
        self.repo = repo
        self.owner = repo.split("/")[0]

    def _api(self, *args: str, body: dict | None = None):
        command = ["gh", "api", *args]
        if body is not None:
            command += ["--input", "-"]
        done = subprocess.run(  # noqa: S603  # nosec B603
            command, input=None if body is None else json.dumps(body), capture_output=True, text=True, check=False
        )
        if done.returncode:
            raise SyncError(f"GitHub refused {args[0]}: {done.stderr.strip()[:300]}")
        return json.loads(done.stdout) if done.stdout.strip() else None

    def tracked(self) -> dict[str, dict]:
        """The issues this script opened, by GlitchTip number. Anyone can open one, so only the bot's count."""
        pages = self._api("--paginate", "--slurp", f"repos/{self.repo}/issues?labels={LABEL}&state=all&per_page=100")
        found = {}
        for issue in sorted((issue for page in pages for issue in page), key=lambda issue: issue["number"]):
            marker = MARKER.search(issue.get("body") or "")
            if marker and issue["user"]["login"] == BOT and "pull_request" not in issue:
                found[marker[1]] = issue | {"due": when(marker[2]), "done": bool(marker[3])}
        return found

    def ensure_labels(self) -> None:
        have = {label["name"] for page in self._labels() for label in page}
        for name, (color, description) in LABELS.items():
            if name not in have:
                body = {"name": name, "color": color, "description": description}
                self._api(f"repos/{self.repo}/labels", body=body)

    def _labels(self):
        return self._api("--paginate", "--slurp", f"repos/{self.repo}/labels?per_page=100")

    def create(self, title: str, body: str, labels: list[str]) -> int:
        issue = {"title": title, "body": body, "labels": labels, "assignees": [self.owner]}
        return self._api(f"repos/{self.repo}/issues", body=issue)["number"]

    def update(self, number: int, **fields) -> None:
        self._api("-X", "PATCH", f"repos/{self.repo}/issues/{number}", body=fields)

    def comment(self, number: int, text: str) -> None:
        self._api(f"repos/{self.repo}/issues/{number}/comments", body={"body": text})


def when(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def shown(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%d %b %Y, %H:%M} UTC ({moment.astimezone(INDIA):%d %b, %H:%M} India)"


def part_of(error: dict) -> tuple[str, str, int]:
    return PARTS.get((error.get("project") or {}).get("platform") or "", OTHER_PART)


def due_row(due: datetime) -> str:
    return f"| **Fix by** | **{shown(due)}** |"


def part_of_issue(issue: dict) -> tuple[str, str, int]:
    """The part named in an issue's text, for an error GlitchTip no longer has."""
    row = PART_ROW.search(issue["body"])
    return next((part for part in PARTS.values() if row and part[0] == row[1]), OTHER_PART)


def error_type(error: dict) -> str:
    """Only the type, like ValueError, without its package. Anything else could hold a visitor's data or a link."""
    name = str((error.get("metadata") or {}).get("type") or "")
    # The last part that is a name: Java numbers its unnamed classes, as in Camera$1.
    parts = [part for part in re.split(r"[.$]", name) if part and not part[0].isdigit()]
    return parts[-1] if TYPE.fullmatch(name) and parts else "Error"


def title_of(error: dict) -> str:
    return f"{part_of(error)[0]} error: {error_type(error)} (GlitchTip {int(error['id'])})"


def is_test(error: dict) -> bool:
    title = error.get("title") or ""
    return any(title.split(": ", 1)[-1].startswith(name) for name in TEST_ERRORS)


def body_of(error: dict, due: datetime, times: list[datetime]) -> str:
    part, _, hours = part_of(error)
    number = int(error["id"])
    lines = [
        f"<!-- glitchtip:{number} due:{due.astimezone(UTC).isoformat(timespec='seconds')} -->",
        "Opened and updated automatically from GlitchTip. Write notes as comments: this text is replaced.",
        "",
        "| | |",
        "|---|---|",
        f"| Part | {part} |",
        f"| Error | `{error_type(error)}` |",
        f"| First seen | {shown(when(error['firstSeen']))} |",
        f"| Last seen | {shown(when(error['lastSeen']))} |",
        f"| Events | {int(error['count'])} |",
        due_row(due),
        "",
        f"**Message and stack trace:** [open it in GlitchTip]({SITE}/{ORG}/issues/{number}) (needs a login).",
        "This repository is public, so they are not copied here.",
        "",
        f"**Event times** (newest {MAX_TIMES} at most)",
        *(f"- {shown(moment)}" for moment in times),
        "",
        "**Done when**",
        "- The cause is fixed, with a test that fails without the fix.",
        f"- The fix is live within {hours} hours, and its pull request says `Closes` with this issue's number.",
        "- The error doesn't come back: if it does, this issue opens again by itself.",
    ]
    return "\n".join(lines) + "\n"


def mark_done(issue: dict) -> str:
    """The issue's text, noting that this script has seen it closed."""
    return MARKER.sub(lambda found: f"<!-- glitchtip:{found[1]} due:{found[2]} done -->", issue["body"], count=1)


def names(issue: dict) -> list[str]:
    return [label["name"] for label in issue["labels"]]


class Sync:
    """One run. `done` counts what happened."""

    def __init__(self, tips: GlitchTip, hub: GitHub, now: datetime):
        self.tips, self.hub, self.now = tips, hub, now
        counts = (
            "opened",
            "updated",
            "reopened",
            "overdue",
            "closed",
            "resolved",
            "waiting",
            "server_waiting",
            "failed",
        )
        self.done = dict.fromkeys(counts, 0)
        self.new: Counter[str] = Counter()
        self.open: Counter[str] = Counter()

    def run(self) -> dict[str, int]:
        errors = {str(int(error["id"])): error for error in self.tips.unresolved()}
        tracked = self.hub.tracked()
        self.hub.ensure_labels()
        for issue in tracked.values():
            if issue["state"] == "open":
                self.open[part_of_issue(issue)[0]] += 1

        for tip, issue in tracked.items():
            self._try(tip, self._track, tip, issue, errors.get(tip))
        # Oldest first, so an error that waited because of the limits is next.
        new = [error for tip, error in errors.items() if tip not in tracked]
        for error in sorted(new, key=lambda error: when(error["firstSeen"])):
            self._try(error["id"], self._open_new, error)
        return self.done

    def _try(self, tip: str, step, *args) -> None:
        try:
            step(*args)
        except (SyncError, KeyError, TypeError, ValueError) as problem:
            self.done["failed"] += 1
            text = str(problem) if isinstance(problem, SyncError) else type(problem).__name__
            print(f"::error::GlitchTip error {tip}: {text}")

    def _due(self, part: tuple[str, str, int]) -> datetime:
        return self.now + timedelta(hours=part[2])

    def _open_new(self, error: dict) -> None:
        part = part_of(error)
        if is_test(error):
            self.tips.set_status(error["id"], "resolved")
            self.done["resolved"] += 1
        elif self.new[part[0]] >= MAX_NEW or self.open[part[0]] >= MAX_OPEN:
            self.done["waiting"] += 1
            self.done["server_waiting"] += part[0] == "Server"
        else:
            body = body_of(error, self._due(part), self.tips.event_times(error["id"]))
            self.hub.create(title_of(error), body, [LABEL, "bug", "priority: high", part[1]])
            self.done["opened"] += 1
            self.new[part[0]] += 1
            self.open[part[0]] += 1

    def _track(self, tip: str, issue: dict, error: dict | None) -> None:
        if issue["state"] == "closed":
            self._after_closing(tip, issue, error)
            return
        if issue["done"]:
            error = error or self.tips.issue(tip)
            if error and error["status"] != "unresolved":
                self.tips.set_status(tip, "unresolved")
            self._again(issue, error, "Opened again by a person")
            return
        if error is None:
            status = (self.tips.issue(tip) or {}).get("status")
            if status in ("resolved", "ignored"):
                self.hub.comment(issue["number"], f"Marked {status} in GlitchTip.")
                reason = "completed" if status == "resolved" else "not_planned"
                self.hub.update(issue["number"], state="closed", state_reason=reason, body=mark_done(issue))
                self.done["closed"] += 1
                return
            # Gone (events are kept 30 days) or just changed: it stays open for a person.
        else:
            # Fetch the event times only when something happened since the last run.
            head = body_of(error, issue["due"], []).split("**Event times**")[0]
            if not issue["body"].replace("\r\n", "\n").startswith(head):
                times = self.tips.event_times(tip)
                self.hub.update(issue["number"], body=body_of(error, issue["due"], times))
                self.done["updated"] += 1
        if issue["due"] < self.now and OVERDUE not in names(issue):
            # The comment first: if the label fails, the next run repeats the comment instead of losing it.
            text = f"@{self.hub.owner} this is past its fix-by time ({shown(issue['due'])}) and still open."
            self.hub.comment(issue["number"], text)
            self.hub.update(issue["number"], labels=[*names(issue), OVERDUE])
            self.done["overdue"] += 1

    def _after_closing(self, tip: str, issue: dict, error: dict | None) -> None:
        fixed = issue.get("state_reason") not in ("not_planned", "duplicate")
        if error and fixed and when(error["lastSeen"]) > when(issue["closed_at"]) + GRACE:
            self._again(issue, error, f"It happened again: {shown(when(error['lastSeen']))}")
            return
        if not issue["done"]:
            self.hub.update(issue["number"], body=mark_done(issue))
        if error:
            self.tips.set_status(tip, "resolved" if fixed else "ignored")
            self.done["resolved"] += 1

    def _again(self, issue: dict, error: dict | None, why: str) -> None:
        """Track the issue again. A fix-by time that is still ahead stays, so closing early never buys time."""
        part = part_of(error) if error else part_of_issue(issue)
        due = issue["due"] if issue["due"] > self.now else self._due(part)
        if error:
            body = body_of(error, due, self.tips.event_times(error["id"]))
        else:
            marker = f"<!-- glitchtip:{MARKER.search(issue['body'])[1]} due:{due.isoformat()} -->"
            body = DUE_ROW.sub(due_row(due), MARKER.sub(marker, issue["body"], count=1), count=1)
        self.hub.comment(issue["number"], f"{why}. To fix by {shown(due)}.")
        labels = [name for name in names(issue) if name != OVERDUE]
        self.hub.update(issue["number"], state="open", labels=labels, body=body)
        if issue["state"] == "closed":
            self.open[part[0]] += 1
        self.done["reopened"] += 1


def check_fields(tips: GlitchTip, part: str) -> tuple[str, list[str]]:
    """The result and its details. Only text written in these scripts, and GlitchTip's number for the error."""
    if part not in report_fields.PARTS:
        return "not checked", ["There is no such part"]
    platform, text, _ = report_fields.PARTS[part]
    try:
        number = tips.newest_test(platform, text)
        if number is None:
            return "not checked", ["GlitchTip has no test error of this part"]
        event = tips.newest_event(number)
        if event is None:
            return "not checked", [f"GlitchTip error {number} has no event any more"]
        found = report_fields.problems(event, part)
    except SyncError as error:
        return "not checked", [str(error)]
    except (report_fields.Unreadable, KeyError, TypeError, ValueError, AttributeError):
        return "not checked", ["GlitchTip's answer is not in the form this check knows"]
    return "fail" if found else "pass", [f"Newest event of GlitchTip error {number}", *found]


def report_check(token: str, part: str) -> int:
    result, details = check_fields(GlitchTip(token), part) if token else ("not checked", ["No GLITCHTIP_TOKEN"])
    name = part if part in report_fields.PARTS else "unknown part"
    lines = [f"Field check, {name}: {result}", "", *(f"- {detail}" for detail in details)]
    print("\n".join(lines))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
    if result != "pass":
        print(f"::error::Field check, {name}: {result} (docs/error-tracking.md, One-time check)")
    return 0 if result == "pass" else 1


def main() -> int:
    token = os.environ.get("GLITCHTIP_TOKEN", "").strip()
    part = os.environ.get("CHECK_FIELDS", "")
    if part not in ("", "none"):
        return report_check(token, part)
    if not token:
        print("::warning::GLITCHTIP_TOKEN is not set, so GlitchTip errors are not tracked (docs/error-tracking.md).")
        return 0
    try:
        done = Sync(GlitchTip(token), GitHub(os.environ["GITHUB_REPOSITORY"]), datetime.now(UTC)).run()
    except SyncError as error:
        print(f"::error::{error}")
        return 1
    print(", ".join(f"{name} {count}" for name, count in done.items()))
    if done["waiting"]:
        limits = f"at most {MAX_NEW} a run and {MAX_OPEN} open for each part"
        print(f"::warning::{done['waiting']} errors wait for an issue: {limits}.")
    if done["server_waiting"]:
        print("::error::Server errors are waiting for an issue.")
    return 1 if done["failed"] or done["server_waiting"] else 0


if __name__ == "__main__":
    sys.exit(main())
