"""Post SonarCloud's result on a pull request as a review (#309): the "7 · SonarCloud review" job.

Waits until SonarCloud has analysed the PR's head commit, then reads the Quality Gate, the
coverage, the security measures, the open issues and the hotspots from SonarCloud's public API
(the project is public, so no token is needed there) and posts one review as the repo's own
"ArtLens SonarCloud" GitHub App (BOT_LOGIN), or as github-actions[bot] until that app is set up:

- approve when the gate passed and nothing is open; otherwise request changes;
- each open issue on a line the PR shows becomes an inline comment, once; comments for issues
  SonarCloud no longer reports are deleted;
- only the newest review stands: every earlier SonarCloud review, by the app or by
  github-actions[bot], is dismissed, so it leaves the Reviewers list.

SonarCloud text is untrusted: it is posted as plain text (Markdown and HTML escaped) and the
only links built are to sonarcloud.io. Advisory: the job is not part of CI status.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

SONAR = "https://sonarcloud.io"
GITHUB = "https://api.github.com"
PROJECT = "Kishor-git22_image-regonization"
MARKER = "<!-- sonarcloud-review -->"
ISSUE_MARKER = "<!-- sonarcloud-issue:{key} -->"
ISSUE_KEY = re.compile(r"<!-- sonarcloud-issue:([A-Za-z0-9_-]{1,64}) -->")
ACTIONS_BOT = "github-actions[bot]"
BOT_SHAPE = re.compile(r"[a-z0-9][a-z0-9-]{0,38}\[bot\]")
RATING = {"1.0": "A", "2.0": "B", "3.0": "C", "4.0": "D", "5.0": "E"}
MEASURES = (
    "coverage,new_coverage,new_lines_to_cover,new_uncovered_lines,"
    "security_rating,new_security_rating,vulnerabilities,new_vulnerabilities,"
    "security_hotspots,new_security_hotspots,new_security_hotspots_reviewed,"
    "new_bugs,new_code_smells,new_duplicated_lines_density"
)
FILE_LIMIT = 15
TEXT_LIMIT = 400
WAIT_SECONDS = 600


# ---------- pure helpers (unit-tested) ----------


def clean(text: object, limit: int = TEXT_LIMIT) -> str:
    """Untrusted text as plain Markdown: no control characters, HTML or Markdown syntax."""
    value = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|~@])", r"\\\1", value)


def sonar_link(path: str, **query: str) -> str:
    """A link to sonarcloud.io only; every query value is URL-encoded."""
    return f"{SONAR}/{path}?" + urllib.parse.urlencode({"id": PROJECT, **query})


def commentable_lines(files: list[dict]) -> dict[str, set[int]]:
    """Right-side lines of each file's diff hunks: the only lines GitHub takes comments on."""
    lines: dict[str, set[int]] = {}
    for file in files:
        patch = file.get("patch") or ""
        seen: set[int] = set()
        line = 0
        for row in patch.splitlines():
            hunk = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", row)
            if hunk:
                line = int(hunk.group(1))
            elif row.startswith("-"):
                continue
            elif line:
                seen.add(line)
                line += 1
        lines[file["filename"]] = seen
    return lines


def issue_path(issue: dict) -> str:
    return str(issue.get("component", "")).split(":", 1)[-1]


def issue_comment(issue: dict) -> str:
    key = str(issue["key"])
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
        raise ValueError(f"unexpected SonarCloud issue key: {key!r}")
    kind = clean(issue.get("type", "ISSUE")).lower().replace("\\_", " ")
    return (
        f"{ISSUE_MARKER.format(key=key)}\n"
        f"**SonarCloud {kind}** ({clean(issue.get('severity', ''))}, rule `{clean(issue.get('rule', ''), 80)}`)\n\n"
        f"{clean(issue.get('message', ''))}\n\n"
        f"[Open in SonarCloud]({sonar_link('project/issues', pullRequest=str(issue['pr']), open=key)})"
    )


def own_logins(bot: str) -> set[str]:
    """The bots whose SonarCloud comments and reviews this job manages: itself and the old one."""
    return {bot, ACTIONS_BOT}


def plan_comments(issues: list[dict], lines: dict[str, set[int]], existing: list[dict], bot: str = ACTIONS_BOT):
    """(new inline comments, issues for the summary instead, ids of comments now stale).

    A comment by the other bot (github-actions[bot] before the app existed) counts as stale, so
    the app posts its own in its place.
    """
    open_keys = {str(issue["key"]) for issue in issues}
    posted, already = {}, set()
    for comment in existing:
        found = ISSUE_KEY.search(comment.get("body", ""))
        author = comment.get("user", {}).get("login")
        if found and author in own_logins(bot):
            posted[comment["id"]] = found.group(1) if author == bot else None
            if author == bot:
                already.add(found.group(1))
    new, elsewhere = [], []
    for issue in issues:
        path, line = issue_path(issue), issue.get("line")
        if line and line in lines.get(path, set()):
            if str(issue["key"]) not in already:
                new.append({"path": path, "line": line, "side": "RIGHT", "body": issue_comment(issue)})
        else:
            elsewhere.append(issue)
    stale = [comment_id for comment_id, key in posted.items() if key is None or key not in open_keys]
    return new, elsewhere, stale


def earlier_reviews(reviews: list[dict], bot: str, keep: int | None) -> list[int]:
    """Ids of earlier SonarCloud reviews still counted in Reviewers: all but the one just posted."""
    return [
        int(review["id"])
        for review in reviews
        if review.get("user", {}).get("login") in own_logins(bot)
        and review.get("state") in ("APPROVED", "CHANGES_REQUESTED")
        and MARKER in (review.get("body") or "")
        and review.get("id") != keep
    ]


def percent(value: str | None) -> str:
    return "n/a" if value is None else f"{float(value):.1f}%"


def rating(value: str | None) -> str:
    return RATING.get(value or "", "n/a")


def decide(gate: dict, issues: list[dict], hotspots: list[dict]) -> str:
    passed = gate.get("status") == "OK"
    return "APPROVE" if passed and not issues and not hotspots else "REQUEST_CHANGES"


def num(measures: dict, key: str) -> str:
    """A count from SonarCloud, as plain text; 0 when it is missing."""
    return clean(measures.get(key) or "0", 20)


def location(item: dict) -> str:
    return f"{clean(issue_path(item), 200)}:{clean(item.get('line', ''), 10)}"


def hotspot_link(pr: int, key: object) -> str:
    key = str(key or "")
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
        return sonar_link("security_hotspots", pullRequest=str(pr), hotspots=key)
    return sonar_link("security_hotspots", pullRequest=str(pr))


def coverage_section(pr: int, m: dict, files: list[dict], run_url: str) -> list[str]:
    new = percent(m.get("new_coverage"))
    uncovered = f"{num(m, 'new_uncovered_lines')} of {num(m, 'new_lines_to_cover')} new lines not covered"
    out = [
        "### Coverage",
        "| | |",
        "|---|---|",
        f"| New code | **{new}** ({uncovered}) |",
        f"| Whole project | **{percent(m.get('coverage'))}** |",
        "",
    ]
    measured = [f for f in files if f.get("new_coverage") is not None]
    low = sorted(measured, key=lambda f: float(f["new_coverage"]))[:FILE_LIMIT]
    if low:
        out += [
            "<details><summary>New-code coverage by file (lowest first)</summary>",
            "",
            "| File | New-code coverage | Uncovered new lines |",
            "|---|---|---|",
        ]
        for f in low:
            out.append(f"| {clean(f['path'], 200)} | {percent(f['new_coverage'])} | {num(f, 'new_uncovered_lines')} |")
        out += ["", "</details>", ""]
    links = f"[Coverage in SonarCloud]({sonar_link('component_measures', pullRequest=str(pr), metric='new_coverage')})"
    if run_url.startswith("https://github.com/"):
        links += f" · [HTML report from CI (artifact `coverage-report`)]({run_url})"
    return [*out, links, ""]


def security_section(pr: int, m: dict, hotspots: list[dict]) -> list[str]:
    reviewed = percent(m.get("new_security_hotspots_reviewed"))
    spots = f"{num(m, 'new_security_hotspots')} ({reviewed} reviewed)"
    out = [
        "### Security",
        "| | New code | Whole project |",
        "|---|---|---|",
        f"| Security rating | **{rating(m.get('new_security_rating'))}** | {rating(m.get('security_rating'))} |",
        f"| Vulnerabilities | {num(m, 'new_vulnerabilities')} | {num(m, 'vulnerabilities')} |",
        f"| Security hotspots | {spots} | {num(m, 'security_hotspots')} |",
        "",
    ]
    if hotspots:
        out.append("**Hotspots to review**")
        for h in hotspots:
            risk = clean(h.get("vulnerabilityProbability"), 20)
            out.append(f"- {risk}: {location(h)}: {clean(h.get('message'))} ([open]({hotspot_link(pr, h.get('key'))}))")
        out.append("")
    return out


def summary(
    pr: int,
    gate: dict,
    measures: dict,
    files: list[dict],
    issues_elsewhere: list[dict],
    issues: list[dict],
    hotspots: list[dict],
    run_url: str,
) -> str:
    passed = gate.get("status") == "OK"
    out = [MARKER, f"## SonarCloud: Quality Gate {'passed ✅' if passed else 'failed ❌'}", ""]
    failed = [c for c in gate.get("conditions", []) if c.get("status") != "OK"]
    if failed:
        out.append("**Failed conditions**")
        for c in failed:
            limit = f"{clean(c.get('comparator'), 4)} {clean(c.get('errorThreshold'), 40)}"
            out.append(f"- `{clean(c.get('metricKey'), 80)}`: {clean(c.get('actualValue'), 40)} (limit {limit})")
        out.append("")
    m = measures
    out += coverage_section(pr, m, files, run_url)
    out += security_section(pr, m, hotspots)
    duplication = percent(m.get("new_duplicated_lines_density"))
    inline = len(issues) - len(issues_elsewhere)
    out += [
        "### Other new-code measures",
        f"Bugs {num(m, 'new_bugs')} · Code smells {num(m, 'new_code_smells')} · Duplication {duplication}",
        "",
        f"**Open issues: {len(issues)}** ({inline} as comments on the changed lines)",
    ]
    for issue in issues_elsewhere:
        kind = f"{clean(issue.get('severity'), 20)} {clean(issue.get('type'), 30)}"
        out.append(f"- {kind}: {location(issue)}: {clean(issue.get('message'))}")
    dashboard = sonar_link("dashboard", pullRequest=str(pr))
    out += ["", f"[Full analysis in SonarCloud]({dashboard}) · advisory, not part of CI status"]
    return "\n".join(out)


# ---------- I/O ----------


def call(url: str, token: str | None = None, method: str = "GET", body: dict | None = None):
    if not url.startswith((SONAR + "/", GITHUB + "/")):
        raise ValueError(f"refusing to call {url}")
    headers = {"Accept": "application/json", "User-Agent": "artlens-ci"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    # Only the two https hosts above can be reached (checked first), as in kpi_report.py.
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310  # nosec B310
        raw = response.read()
    return json.loads(raw) if raw else None


def sonar(path: str, **query: str):
    return call(f"{SONAR}/api/{path}?" + urllib.parse.urlencode(query))


def wait_for_analysis(pr: int, sha: str) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        prs = sonar("project_pull_requests/list", project=PROJECT).get("pullRequests", [])
        found = next((p for p in prs if p.get("key") == str(pr)), {})
        if found.get("commit", {}).get("sha") == sha:
            return
        if time.monotonic() > deadline:
            raise TimeoutError(f"SonarCloud has not analysed {sha} of PR #{pr} after {WAIT_SECONDS}s")
        time.sleep(15)


def paged(path: str, field: str, **query: str) -> list[dict]:
    items, page = [], 1
    while True:
        data = sonar(path, ps="100", p=str(page), **query)
        items += data.get(field, [])
        total = data.get("paging", data).get("total", 0)
        if page * 100 >= min(total, 500):
            return items
        page += 1


def github_paged(path: str, token: str) -> list[dict]:
    items, page = [], 1
    while True:
        batch = call(f"{GITHUB}/{path}?per_page=100&page={page}", token)
        items += batch
        if len(batch) < 100:
            return items
        page += 1


def main() -> int:
    token = os.environ["GH_TOKEN"]
    bot = os.environ.get("BOT_LOGIN") or ACTIONS_BOT
    if not BOT_SHAPE.fullmatch(bot):
        raise ValueError("unexpected BOT_LOGIN")
    repo = os.environ["REPO"]
    pr = int(os.environ["PR"])
    sha = os.environ["SHA"]
    run_url = os.environ.get("RUN_URL", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("unexpected REPO or SHA")

    wait_for_analysis(pr, sha)
    key = {"pullRequest": str(pr)}
    gate = sonar("qualitygates/project_status", projectKey=PROJECT, **key)["projectStatus"]
    raw = sonar("measures/component", component=PROJECT, metricKeys=MEASURES, **key)["component"]["measures"]
    measures = {m["metric"]: m.get("value", (m.get("periods") or [{}])[0].get("value")) for m in raw}
    tree = paged(
        "measures/component_tree",
        "components",
        component=PROJECT,
        metricKeys="new_coverage,new_uncovered_lines",
        qualifiers="FIL",
        strategy="leaves",
        **key,
    )
    files = []
    for c in tree:
        values = {
            m["metric"]: m.get("value", (m.get("periods") or [{}])[0].get("value")) for m in c.get("measures", [])
        }
        files.append({"path": c.get("path", ""), **values})
    issues = paged("issues/search", "issues", componentKeys=PROJECT, resolved="false", **key)
    for issue in issues:
        issue["pr"] = pr
    hotspots = paged("hotspots/search", "hotspots", projectKey=PROJECT, status="TO_REVIEW", **key)

    base = f"repos/{repo}/pulls/{pr}"
    lines = commentable_lines(github_paged(f"{base}/files", token))
    new, elsewhere, stale = plan_comments(issues, lines, github_paged(f"{base}/comments", token), bot)
    for comment_id in stale:
        call(f"{GITHUB}/repos/{repo}/pulls/comments/{int(comment_id)}", token, "DELETE")
    event = decide(gate, issues, hotspots)
    body = summary(pr, gate, measures, files, elsewhere, issues, hotspots, run_url)
    review = {"commit_id": sha, "event": event, "body": body, "comments": new}
    posted = call(f"{GITHUB}/{base}/reviews", token, "POST", review)
    for review_id in earlier_reviews(github_paged(f"{base}/reviews", token), bot, posted.get("id")):
        call(
            f"{GITHUB}/{base}/reviews/{review_id}/dismissals",
            token,
            "PUT",
            {"message": "Replaced by the newest SonarCloud review.", "event": "DISMISS"},
        )
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with Path(summary_file).open("a", encoding="utf-8") as out:
            out.write(body + "\n")
    print(f"SonarCloud review: {event}, {len(new)} new comment(s), {len(stale)} stale removed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
