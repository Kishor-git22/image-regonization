"""Build the KPI report from GitHub and the repository, and write it into the README.

    python .github/scripts/kpi_report.py                      # fetch from GitHub, write the report
    python .github/scripts/kpi_report.py --period weekly --since 2026-11-01 --until 2026-11-30

Needs GH_TOKEN (or GITHUB_TOKEN) with read access to the repository, and GITHUB_REPOSITORY
(owner/name). What it shows is set in docs/kpi/settings.toml.

Writes:
  docs/kpi/README.md           the full report
  docs/kpi/*.svg               charts
  docs/kpi/tests.csv           one row per day: test functions and lines of product code
  docs/kpi/milestones.csv      one row per day and milestone: open and closed issues
  website/data/kpi.json        the website dashboard's figures
  website/data/updates.json    the website's saved release list, from CHANGELOG.md
  README.md                    only the part between the KPI markers

Recognition figures come from docs/kpi/recognition.csv, which `artlens_ai.eval --kpi` appends
to: the evaluation needs the image index, which only exists on a developer machine. Scan speed
comes from docs/kpi/speed.csv (`artlens_ai.speed` and `eval --kpi`). CI tool and test-suite
times come from each CI run's jobs and steps. The model comparison comes from docs/kpi/models/
(model_kpi.py).
"""

import argparse
import ast
import csv
import html
import json
import math
import os
import re
import statistics
import sys
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import model_kpi

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "ai"))  # release_notes needs only the standard library
from artlens_ai import release_notes  # noqa: E402

KPI_DIR = ROOT / "docs" / "kpi"
START_MARK = "<!-- KPI:START -->"
END_MARK = "<!-- KPI:END -->"
API = "https://api.github.com"
PERIODS = ("daily", "weekly", "biweekly", "monthly")
SECTIONS = ("ceo", "product", "speed", "api", "cto", "tools", "delivery")
ENDPOINT = re.compile(r"@(?:app|router)\.(get|post|put|patch|delete)\(\s*\"([^\"]+)\"")
METRICS = (
    "recall", "wrong_matches", "p95_ms", "catalog", "tests", "ci_pass_rate", "lead_time",
    "prs_merged", "releases", "change_failure_rate", "recovery_time", "issues_closed",
    "scan_p50_ms", "test_time", "ci_failure_rate", "flaky_rate",
)  # fmt: skip
VIEWS = ("full", "angled", "screen", "partial", "zoomed", "cluttered", "oldcam")
VIEW_LABELS = {"oldcam": "Old camera"}
SOURCE_DIRS = ("backend/artlens_api", "ai/artlens_ai")
RELEASE_BOT_BRANCH = "release-please--"
TEST_DIRS = ("backend/tests", "ai/tests", ".github/scripts")
MAX_PAGES = 20
# CI runs whose jobs and steps are fetched for tool and test times: one API call each.
MAX_JOB_RUNS = 100
# Timed with the tests, but not a test suite itself.
COVERAGE_MERGE = "Coverage merge"
# The website's browser tests. The dashboard counts them apart from the other suites.
PLAYWRIGHT = "Website tests (Playwright)"
# Each CI step we time, by step name: (group, label). "Lint" and "Dependency audit" exist in two
# jobs, so the mobile job's are told apart in tool_for().
TOOLS = {
    "Formatting": ("Lint", "Ruff format"),
    "Lint": ("Lint", "Ruff lint"),
    "Type-check": ("Lint", "Mobile type-check"),
    "Dependency audit": ("Security", "pip-audit"),
    "Static analysis (bandit)": ("Security", "Bandit"),
    "Scan pull request commits for secrets": ("Security", "Gitleaks"),
    "Static analysis (Semgrep)": ("Security", "Semgrep"),
    "Scan the image (Trivy)": ("Security", "Trivy"),
    "Test api": ("Tests", "API tests"),
    "Test ai": ("Tests", "AI tests"),
    "Test ci": ("Tests", "CI script tests"),
    "Tests (coverage threshold in package.json)": ("Tests", "Mobile tests"),
    "Playwright tests (desktop and phone)": ("Tests", PLAYWRIGHT),
    "Merge coverage and check the threshold": ("Tests", COVERAGE_MERGE),
}
# Speed rows scanned live on a phone against the server. Evaluations run offline, so they are charted
# and compared apart and never feed the README tile or the before/after line.
LIVE_SOURCES = ("phone", "demo")
# Fewer recognised scans than this on either side and the before/after line is left out.
MIN_COMPARE_SCANS = 10
MOBILE_TOOLS = {"Lint": ("Lint", "Mobile lint"), "Dependency audit": ("Security", "npm audit")}


class SettingsError(ValueError):
    """docs/kpi/settings.toml asks for something the report does not have."""


# ---------- settings ----------


def load_settings(path: Path) -> dict:
    """Read and check the settings file. Unknown names fail loudly instead of being skipped."""
    settings = tomllib.loads(path.read_text())
    periods = settings.get("periods", list(PERIODS))
    if not periods or not set(periods) <= set(PERIODS):
        raise SettingsError(f"periods must be some of {', '.join(PERIODS)}; got {periods}")
    metrics = settings.get("readme_metrics", [])
    unknown = [name for name in metrics if name not in METRICS]
    if unknown:
        raise SettingsError(f"unknown readme_metrics {unknown}; choose from {', '.join(METRICS)}")
    sections = settings.get("sections", {})
    unknown = [name for name in sections if name not in SECTIONS]
    if unknown:
        raise SettingsError(f"unknown sections {unknown}; choose from {', '.join(SECTIONS)}")
    days = settings.get("history_days", 90)
    if not isinstance(days, int) or not 1 <= days <= 3650:
        raise SettingsError(f"history_days must be a whole number from 1 to 3650; got {days!r}")
    start = settings.get("project_start", date(2026, 11, 9))
    if not isinstance(start, date):
        raise SettingsError("project_start must be a date, like 2026-11-09")
    return {
        "periods": periods,
        "history_days": days,
        "project_start": start,
        "readme_metrics": metrics,
        "sections": {name: bool(sections.get(name, True)) for name in SECTIONS},
        "targets": settings.get("targets", {}),
        "ceo": settings.get("ceo", {}),
        "slo": settings.get("slo", {}),
    }


# ---------- periods ----------


def bucket(day: date, period: str, start: date) -> date:
    """The first day of the period that `day` falls in."""
    if period == "daily":
        return day
    if period == "weekly":
        return day - timedelta(days=day.weekday())
    if period == "biweekly":
        return start + timedelta(days=((day - start).days // 14) * 14)
    if period == "monthly":
        return day.replace(day=1)
    raise SettingsError(f"unknown period {period}")


def period_label(first: date, period: str) -> str:
    if period == "daily":
        return first.strftime("%a %d %b")
    if period == "monthly":
        return first.strftime("%b %Y")
    last = first + timedelta(days=6 if period == "weekly" else 13)
    return f"{first:%d %b} – {last:%d %b}"


# ---------- reading GitHub ----------


def _get(url: str, token: str) -> tuple[object, str | None]:
    if not url.startswith(API + "/"):
        raise ValueError("only the GitHub API is called")
    request = urllib.request.Request(  # noqa: S310 - the URL is checked above
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "artlens-kpi-report",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310  # nosec B310
        link = response.headers.get("Link", "")
        body = json.load(response)
    match = re.search(r'<([^>]+)>;\s*rel="next"', link)
    return body, match.group(1) if match else None


def _paged(path: str, token: str, key: str | None = None) -> list[dict]:
    url: str | None = f"{API}{path}"
    items: list[dict] = []
    for _ in range(MAX_PAGES):
        if not url:
            break
        body, url = _get(url, token)
        items.extend(body[key] if key else body)  # type: ignore[index, arg-type]
    return items


def _jobs_of(base: str, runs: list[dict], token: str) -> dict:
    """Each run's jobs and steps. A run whose jobs cannot be read is left out, not the whole report."""
    jobs = {}
    for run in runs:
        try:
            jobs[run["id"]] = _paged(f"{base}/actions/runs/{int(run['id'])}/jobs?per_page=100", token, key="jobs")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError) as error:
            print(f"jobs of CI run {int(run['id'])} skipped: {type(error).__name__}", file=sys.stderr)
    return jobs


def fetch(repo: str, token: str) -> dict:
    """Everything the report needs from GitHub, as plain lists."""
    if not re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", repo):
        raise ValueError("GITHUB_REPOSITORY must look like owner/name")
    base = f"/repos/{repo}"
    runs = _paged(f"{base}/actions/workflows/ci.yml/runs?per_page=100", token, key="workflow_runs")
    recent = [r for r in runs if r.get("status") == "completed"][:MAX_JOB_RUNS]
    return {
        "pulls": _paged(f"{base}/pulls?state=closed&per_page=100", token),
        "runs": runs,
        "jobs": _jobs_of(base, recent, token),
        "issues": [i for i in _paged(f"{base}/issues?state=all&per_page=100", token) if "pull_request" not in i],
        "milestones": _paged(f"{base}/milestones?state=all&per_page=100", token),
        "releases": _paged(f"{base}/releases?per_page=100", token),
    }


# ---------- turning GitHub data into rows ----------


def _when(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def pr_kind(title: str, user: str) -> str:
    if user.startswith("dependabot"):
        return "Dependency update"
    prefix = title.split(":", 1)[0].split("(", 1)[0].strip().lower() if ":" in title else ""
    return {
        "feat": "Feature", "fix": "Fix", "perf": "Feature", "docs": "Docs",
        "ci": "CI / tooling", "build": "CI / tooling", "test": "CI / tooling",
    }.get(prefix, "Release" if title.startswith("chore: release") else "Other")  # fmt: skip


@dataclass(frozen=True)
class Data:
    prs: list[dict]
    runs: list[dict]
    issues: list[dict]
    milestones: list[dict]
    releases: list[dict]
    steps: list[dict] = field(default_factory=list)
    timed_runs: int = 0


def tool_for(job_name: str, step_name: str) -> tuple[str, str] | None:
    """(group, label) of a CI step we time, or None for set-up steps."""
    if "mobile" in job_name.lower() and step_name in MOBILE_TOOLS:
        return MOBILE_TOOLS[step_name]
    return TOOLS.get(step_name)


def shape_steps(jobs: dict) -> list[dict]:
    """Every timed CI step that passed or failed; skipped and cancelled ones say nothing."""
    steps = []
    for job_list in jobs.values():
        for job in job_list:
            for step in job.get("steps") or []:
                tool = tool_for(job.get("name", ""), step.get("name", ""))
                started, ended = _when(step.get("started_at")), _when(step.get("completed_at"))
                if not tool or step.get("conclusion") not in ("success", "failure") or not started or not ended:
                    continue
                steps.append(
                    {
                        "at": started,
                        "day": started.date(),
                        "group": tool[0],
                        "tool": tool[1],
                        "ok": step["conclusion"] == "success",
                        "seconds": max(0.0, (ended - started).total_seconds()),
                    }
                )
    steps.sort(key=lambda s: s["at"])
    return steps


def shape(raw: dict) -> Data:
    prs = []
    for pr in raw["pulls"]:
        merged = _when(pr.get("merged_at"))
        if not merged:
            continue
        opened = _when(pr["created_at"])
        prs.append(
            {
                "day": merged.date(),
                "kind": pr_kind(pr["title"], pr["user"]["login"]),
                "lead_hours": (merged - opened).total_seconds() / 3600,
            }
        )
    runs = []
    for run in raw["runs"]:
        if run.get("status") != "completed" or run.get("conclusion") not in ("success", "failure"):
            continue
        # The release bot's PRs start no jobs, and GitHub marks those runs failed: not a test result.
        if (run.get("head_branch") or "").startswith(RELEASE_BOT_BRANCH):
            continue
        started, ended = _when(run["run_started_at"] or run["created_at"]), _when(run["updated_at"])
        runs.append(
            {
                "at": started,
                "day": started.date(),
                "ok": run["conclusion"] == "success",
                "main": run.get("head_branch") == "main" and run.get("event") == "push",
                # Passed only on a re-run of the same commit: a flaky failure before it.
                "flaky": run["conclusion"] == "success" and int(run.get("run_attempt") or 1) > 1,
                "minutes": max(0.0, (ended - started).total_seconds() / 60),
            }
        )
    runs.sort(key=lambda r: r["at"])
    issues = [{"day": _when(i["closed_at"]).date()} for i in raw["issues"] if i.get("closed_at")]
    milestones = [
        {
            "title": m["title"],
            "due": (_when(m["due_on"]).date() if m.get("due_on") else None),
            "open": m["open_issues"],
            "closed": m["closed_issues"],
        }
        for m in raw["milestones"]
    ]
    milestones.sort(key=lambda m: (m["due"] or date.max, m["title"]))
    releases = [
        {"tag": r["tag_name"], "day": _when(r["published_at"]).date()} for r in raw["releases"] if r.get("published_at")
    ]
    releases.sort(key=lambda r: r["day"])
    jobs = raw.get("jobs", {})
    return Data(prs, runs, issues, milestones, releases, shape_steps(jobs), len(jobs))


# ---------- reading the repository ----------


def count_tests(root: Path) -> tuple[int, int]:
    """(test functions, lines of product code) in the repository as it is now."""
    tests = 0
    for folder in TEST_DIRS:
        for path in (root / folder).rglob("test_*.py"):
            tree = ast.parse(path.read_text())
            tests += sum(
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_")
                for node in ast.walk(tree)
            )
    lines = sum(
        sum(1 for line in path.read_text().splitlines() if line.strip())
        for folder in SOURCE_DIRS
        for path in (root / folder).rglob("*.py")
    )
    return tests, lines


def endpoints(root: Path) -> list[tuple[str, str]]:
    """(method, path) for every route in the API package."""
    found = []
    for path in sorted((root / "backend" / "artlens_api").glob("*.py")):
        found += [(method.upper(), route) for method, route in ENDPOINT.findall(path.read_text())]
    return found


def count_api_tests(root: Path) -> int:
    total = 0
    for path in (root / "backend" / "tests").rglob("test_*.py"):
        tree = ast.parse(path.read_text())
        total += sum(
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test_")
            for node in ast.walk(tree)
        )
    return total


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def upsert_daily(rows: list[dict], new: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """Replace today's rows that share `keys`, keep every other row; returns a new list."""
    replaced = {tuple(row[k] for k in keys) for row in new}
    kept = [row for row in rows if tuple(row[k] for k in keys) not in replaced]
    return sorted([*kept, *new], key=lambda row: tuple(row[k] for k in keys))


# ---------- metrics ----------


def _num(value: str | None) -> float | None:
    """A CSV cell as a number; empty or unreadable cells (a hand edit, "n/a") count as missing."""
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def recovery_hours(runs: list[dict]) -> list[float]:
    """Time from each failed CI run on main to the next passing one."""
    gaps, failed_at = [], None
    for run in (r for r in runs if r["main"]):
        if not run["ok"] and failed_at is None:
            failed_at = run["at"]
        elif run["ok"] and failed_at is not None:
            gaps.append((run["at"] - failed_at).total_seconds() / 3600)
            failed_at = None
    return gaps


def tool_stats(steps: list[dict]) -> list[dict]:
    """Per tool: runs, failure rate, median / p95 / slowest seconds and the latest result."""
    out = []
    for group, tool in dict.fromkeys((s["group"], s["tool"]) for s in steps):
        mine = [s for s in steps if s["tool"] == tool]
        seconds = sorted(s["seconds"] for s in mine)
        out.append(
            {
                "group": group,
                "tool": tool,
                "runs": len(mine),
                "fail_rate": sum(not s["ok"] for s in mine) / len(mine),
                "median_s": statistics.median(seconds),
                "p95_s": seconds[min(len(seconds) - 1, round(0.95 * (len(seconds) - 1)))],
                "max_s": seconds[-1],
                "latest_ok": mine[-1]["ok"],
            }
        )
    order = {"Lint": 0, "Security": 1, "Tests": 2}
    return sorted(out, key=lambda r: (order.get(r["group"], 9), r["tool"]))


def live_rows(speed: list[dict]) -> list[dict]:
    """Live phone rows with a recognised p50, oldest first."""
    return sorted(
        (r for r in speed if r.get("source") in LIVE_SOURCES and _num(r.get("match_p50_ms")) is not None),
        key=lambda r: r.get("at", ""),
    )


def latest_speed(speed: list[dict]) -> float | None:
    """Recognised-scan p50 of the newest live phone session; evaluation rows never count."""
    rows = live_rows(speed)
    return _num(rows[-1]["match_p50_ms"]) if rows else None


def before_after(speed: list[dict]) -> str | None:
    """First vs newest live session, both with enough recognised scans; None when not comparable."""
    rows = [r for r in live_rows(speed) if (_num(r.get("matched")) or 0) >= MIN_COMPARE_SCANS]
    if len(rows) < 2:
        return None
    first, last = rows[0], rows[-1]
    before, after = _num(first["match_p50_ms"]), _num(last["match_p50_ms"])
    if before is None or after is None or before <= 0:
        return None
    return (
        f"Live phone scans, recognised p50: **{before:,.0f} ms → {after:,.0f} ms** ({(after - before) / before:+.0%}), "
        f"{first['date']} ({first['matched']} scans) to {last['date']} ({last['matched']} scans). "
        "Evaluation rows are left out: they run offline."
    )


def headline(data: Data, recognition: list[dict], tests_now: int, speed: list[dict] | None = None) -> dict:
    last = recognition[-1] if recognition else {}
    main_runs = [r for r in data.runs if r["main"]]
    suites = [row for row in tool_stats(data.steps) if row["group"] == "Tests"]
    pass_rate = (sum(r["ok"] for r in data.runs) / len(data.runs)) if data.runs else None
    return {
        "recall": _num(last.get("recall_overall")),
        "wrong_matches": _num(last.get("false_matches")),
        "p95_ms": _num(last.get("p95_ms")),
        "catalog": _num(last.get("indexed_artworks")),
        "tests": tests_now,
        "ci_pass_rate": pass_rate,
        "lead_time": median([p["lead_hours"] for p in data.prs if p["kind"] != "Release"]),
        "prs_merged": len(data.prs),
        "releases": len(data.releases),
        "change_failure_rate": (sum(not r["ok"] for r in main_runs) / len(main_runs)) if main_runs else None,
        "recovery_time": median(recovery_hours(data.runs)),
        "issues_closed": len(data.issues),
        "scan_p50_ms": latest_speed(speed or []),
        "test_time": sum(row["median_s"] for row in suites) if suites else None,
        "ci_failure_rate": None if pass_rate is None else 1 - pass_rate,
        "flaky_rate": (sum(r.get("flaky", False) for r in data.runs) / len(data.runs)) if data.runs else None,
    }


def _seconds(value: float) -> str:
    # GitHub times steps to the whole second, so anything shorter reads "< 1 s", not a made-up ms.
    if value < 1:
        return "< 1 s"
    return f"{value:.0f} s" if value < 120 else f"{value / 60:.1f} min"


def _hours(value: float) -> str:
    return f"{value * 60:.0f} min" if value < 1 else f"{value:.1f} h"


LABELS = {
    "recall": ("Recognition (overall)", lambda v: f"{v:.0%}"),
    "wrong_matches": ("Wrong matches shown", lambda v: f"{v:.0f}"),
    "p95_ms": ("Scan time, p95", lambda v: f"{v:,.0f} ms"),
    "catalog": ("Artworks indexed", lambda v: f"{v:,.0f}"),
    "tests": ("Automated tests", lambda v: f"{v:,}"),
    "ci_pass_rate": ("CI pass rate", lambda v: f"{v:.0%}"),
    "lead_time": ("PR lead time, median", lambda v: _hours(v)),
    "prs_merged": ("Pull requests merged", lambda v: f"{v:,}"),
    "releases": ("Releases", lambda v: f"{v:,}"),
    "change_failure_rate": ("Change failure rate", lambda v: f"{v:.0%}"),
    "recovery_time": ("Time to recover, median", lambda v: _hours(v)),
    "issues_closed": ("Issues closed", lambda v: f"{v:,}"),
    "scan_p50_ms": ("Scan time, p50 (recognised)", lambda v: f"{v:,.0f} ms"),
    "test_time": ("Test suites, summed time", lambda v: _seconds(v)),
    "ci_failure_rate": ("CI failure rate", lambda v: f"{v:.0%}"),
    "flaky_rate": ("Flaky CI runs", lambda v: f"{v:.0%}"),
}
# Whether a bigger number is better, for comparing against a target.
HIGHER_BETTER = frozenset({"recall", "ci_pass_rate", "precision"})
LOWER_BETTER = frozenset(
    {"wrong_matches", "p95_ms", "lead_time", "scan_p50_ms", "test_time", "ci_failure_rate", "flaky_rate"}
)
TARGET_KEY = {"lead_time": "lead_time_hours", "test_time": "test_time_s"}


def status(name: str, value: float | None, targets: dict) -> str:
    target = targets.get(TARGET_KEY.get(name, name))
    if value is None or target is None or name not in HIGHER_BETTER | LOWER_BETTER:
        return ""
    on_target = value >= target if name in HIGHER_BETTER else value <= target
    return "🟢" if on_target else "🔴"


def fmt(name: str, value: float | None) -> str:
    return "—" if value is None else LABELS[name][1](value)


def period_rows(data: Data, tests_rows: list[dict], period: str, start: date, since: date, until: date) -> list[dict]:
    """One row per period between `since` and `until`, newest first."""
    rows: dict[date, dict] = {}

    def row(day: date) -> dict | None:
        if not since <= day <= until:
            return None
        first = bucket(day, period, start)
        return rows.setdefault(
            first, {"first": first, "prs": [], "runs": [], "releases": 0, "issues": 0, "tests": None}
        )

    for pr in data.prs:
        if (r := row(pr["day"])) is not None:
            r["prs"].append(pr)
    for run in data.runs:
        if (r := row(run["day"])) is not None:
            r["runs"].append(run)
    for release in data.releases:
        if (r := row(release["day"])) is not None:
            r["releases"] += 1
    for issue in data.issues:
        if (r := row(issue["day"])) is not None:
            r["issues"] += 1
    for snapshot in tests_rows:
        day = date.fromisoformat(snapshot["date"])
        if (r := row(day)) is not None:
            r["tests"] = int(snapshot["test_functions"])  # rows are sorted, so the last one wins
    return sorted(rows.values(), key=lambda r: r["first"], reverse=True)


# ---------- output ----------


def md(text: object) -> str:
    """Make text from GitHub safe inside a Markdown table cell."""
    return re.sub(r"([\\`*_{}\[\]<>|#])", r"\\\1", html.unescape(str(text))).replace("\n", " ")


def svg_line(
    series: dict[str, list[tuple[str, float]]],
    title: str,
    percent: bool = False,
    target: float | None = None,
    order: list[str] | None = None,
) -> str:
    """A small line chart; works without any library and on GitHub's light and dark themes.

    The x-axis follows `order` when given, else the labels in order of first appearance.
    """
    width, height, left, right, top, bottom = 640, 260, 48, 16, 34, 40
    # Names that don't fit on the legend's row go on the next one, and the picture grows with it.
    legend, legend_x, row = [], left, 0
    for name in series:
        name_width = 14 + 7 * len(name)
        if legend_x > left and legend_x + name_width > width:
            legend_x, row = left, row + 1
        legend.append((legend_x, row))
        legend_x += name_width + 16
    height, bottom = height + 16 * row, bottom + 16 * row
    labels = order or list(dict.fromkeys(label for points in series.values() for label, _ in points))
    values = [v for points in series.values() for _, v in points] + ([target] if target is not None else [])
    top_value = max([*values, 1e-09]) * 1.1
    if percent:
        top_value = min(1.0, max(top_value, 0.1))
    x_step = (width - left - right) / max(1, len(labels) - 1)

    def x(label: str) -> float:
        return left + labels.index(label) * x_step if len(labels) > 1 else (left + width - right) / 2

    def y(value: float) -> float:
        return top + (height - top - bottom) * (1 - value / top_value)

    colors = ["#2f6fdf", "#c2410c", "#15803d", "#7c3aed", "#b45309", "#0e7490"]
    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            'font-family="sans-serif" font-size="11">'
        ),
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="20" font-size="14" fill="#111">{html.escape(title)}</text>',
    ]
    for i in range(5):
        value = top_value * i / 4
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="#e5e5e5"/>')
        text = f"{value:.0%}" if percent else f"{value:,.0f}"
        out.append(f'<text x="{left - 6}" y="{y(value) + 4:.1f}" text-anchor="end" fill="#555">{text}</text>')
    if target is not None:
        out.append(
            f'<line x1="{left}" x2="{width - right}" y1="{y(target):.1f}" y2="{y(target):.1f}" '
            'stroke="#dc2626" stroke-dasharray="5 4"/>'
        )
        out.append(f'<text x="{width - right}" y="{y(target) - 4:.1f}" text-anchor="end" fill="#dc2626">target</text>')
    every = max(1, len(labels) // 8)
    for i, label in enumerate(labels):
        if i % every == 0 or i == len(labels) - 1:
            # The last label ends at the right edge instead of being cut off by it.
            anchor = "end" if i == len(labels) - 1 and len(labels) > 1 else "middle"
            out.append(
                f'<text x="{x(label):.1f}" y="{height - bottom + 16}" text-anchor="{anchor}" fill="#555">'
                f"{html.escape(label)}</text>"
            )
    for (name, points), color, (legend_x, legend_row) in zip(series.items(), colors, legend, strict=False):
        legend_y = height - 14 - 16 * (row - legend_row)
        path = " ".join(f"{'M' if i == 0 else 'L'}{x(lab):.1f},{y(v):.1f}" for i, (lab, v) in enumerate(points))
        out.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2"/>')
        out.extend(f'<circle cx="{x(lab):.1f}" cy="{y(v):.1f}" r="3" fill="{color}"/>' for lab, v in points)
        out.append(f'<rect x="{legend_x}" y="{legend_y}" width="10" height="10" fill="{color}"/>')
        out.append(f'<text x="{legend_x + 14}" y="{legend_y + 9}" fill="#333">{html.escape(name)}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def weekly_tool_series(steps: list[dict], group: str, start: date, since: date) -> dict[str, list[tuple[str, float]]]:
    """Median seconds per week of each tool in `group`, oldest week first."""
    series: dict[str, list[tuple[str, float]]] = {}
    for tool in dict.fromkeys(s["tool"] for s in steps if s["group"] == group):
        weeks: dict[date, list[float]] = {}
        for step in steps:
            if step["tool"] == tool and step["day"] >= since:
                weeks.setdefault(bucket(step["day"], "weekly", start), []).append(step["seconds"])
        series[tool] = [(f"{week:%d %b}", statistics.median(weeks[week])) for week in sorted(weeks)]
    return {name: points for name, points in series.items() if points}


def speed_chart(speed: list[dict], target: float | None) -> str:
    rows = sorted(speed, key=lambda r: r.get("at", ""))
    labels = [f"{i} · {r.get('date', '')[5:]}" for i, r in enumerate(rows, 1)]
    pairs = list(zip(labels, rows, strict=True))

    def points(column: str, live: bool) -> list[tuple[str, float]]:
        return [
            (lab, value)
            for lab, r in pairs
            if (value := _num(r.get(column))) is not None and (r.get("source") in LIVE_SOURCES) == live
        ]

    series = {
        "Phone, recognised p50": points("match_p50_ms", True),
        "Phone, recognised p95": points("match_p95_ms", True),
        "Phone, not recognised p50": points("miss_p50_ms", True),
        "Eval, recognised p50": points("match_p50_ms", False),
    }
    return svg_line(
        {k: v for k, v in series.items() if v}, "Scan time on the server (ms), each test run", target=target
    )


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
HISTORY_JUMP = 0.4  # a p95 change of 40% or more from the run before gets a note naming the change


def _short_stage(stage: str, limit: int = 26) -> str:
    """The first clause of an evaluation's name, short enough to sit on the chart."""
    text = re.split(r"[(:;\n]", stage or "", maxsplit=1)[0].strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _secs(ms: float) -> str:
    return f"{ms / 1000:.2f} s"


def speed_history_chart(recognition: list[dict], target: float | None = None) -> str | None:
    """Server time per scan at every matcher evaluation since the start: p50 and p95 of all scans.

    Every run keeps its place on the x-axis; a run without a value breaks the line instead of
    bridging it. Runs where p95 moved by HISTORY_JUMP or more are labelled with what changed.
    """
    rows = sorted(recognition, key=lambda r: r.get("at") or r.get("date") or "")
    p50 = [_num(r.get("p50_ms")) for r in rows]
    p95 = [_num(r.get("p95_ms")) for r in rows]
    if not any(v is not None for v in p50 + p95):
        return None

    width, height, left, right, top, bottom = 960, 400, 60, 30, 92, 64
    values = [v for v in p50 + p95 if v is not None] + ([target] if target is not None else [])
    top_ms = max(values) * 1.12
    step_ms = next(s for s in (100, 250, 500, 1000, 2000, 5000, 10**9) if top_ms / s <= 7)
    plot_w, plot_h = width - left - right, height - top - bottom

    def x(i: int) -> float:
        return left + plot_w * (i / (len(rows) - 1) if len(rows) > 1 else 0.5)

    def y(ms: float) -> float:
        return top + plot_h * (1 - ms / top_ms)

    def esc(text: str) -> str:
        return html.escape(text, quote=True)

    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            'font-family="sans-serif" font-size="11">'
        ),
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="22" font-size="15" font-weight="bold" fill="#111">Scan time since the start</text>',
        (
            f'<text x="{left}" y="40" fill="#555">Server time per scan, all scans (recognised and missed), '
            "at each matcher evaluation. Hover a point for the run.</text>"
        ),
    ]

    peak = max((i for i, v in enumerate(p95) if v is not None), key=lambda i: p95[i], default=None)
    last = max((i for i, v in enumerate(p95) if v is not None), default=None)
    if peak is not None and last is not None and last > peak:
        change = (p95[last] - p95[peak]) / p95[peak]
        out.append(
            f'<text x="{width - right}" y="22" text-anchor="end" font-size="14" font-weight="bold" fill="#15803d">'
            f"p95 {_secs(p95[peak])} → {_secs(p95[last])} ({change:+.0%}) since the slowest run</text>"
        )
        # Two phases, both read from the data: slower up to the slowest run, faster after it.
        for start, end, colour, name in (
            (0, peak, "#fdf2f2", "Getting slower"),
            (peak, last, "#f0fdf4", "Faster again"),
        ):
            if end > start:
                out += [
                    (
                        f'<rect x="{x(start):.1f}" y="{top}" width="{x(end) - x(start):.1f}" '
                        f'height="{plot_h}" fill="{colour}"/>'
                    ),
                    (
                        f'<text x="{(x(start) + x(end)) / 2:.1f}" y="{top + 14}" text-anchor="middle" '
                        f'fill="#777">{name}</text>'
                    ),
                ]

    ms = 0
    while ms <= top_ms:
        out += [
            f'<line x1="{left}" x2="{width - right}" y1="{y(ms):.1f}" y2="{y(ms):.1f}" stroke="#e5e5e5"/>',
            f'<text x="{left - 6}" y="{y(ms) + 4:.1f}" text-anchor="end" fill="#555">{ms / 1000:g} s</text>',
        ]
        ms += step_ms
    if target is not None:
        out += [
            (
                f'<line x1="{left}" x2="{width - right}" y1="{y(target):.1f}" y2="{y(target):.1f}" '
                'stroke="#b91c1c" stroke-dasharray="6 4"/>'
            ),
            (
                f'<text x="{width - right}" y="{y(target) - 5:.1f}" text-anchor="end" fill="#b91c1c">'
                f"p95 target {_secs(target)}</text>"
            ),
        ]

    shown, shown_x = None, -100.0
    for i, r in enumerate(rows):
        day = r.get("date", "")
        if day and day != shown and x(i) - shown_x >= 48:  # dates too close together would overlap
            shown, shown_x = day, x(i)
            out.append(
                f'<text x="{x(i):.1f}" y="{height - bottom + 16}" text-anchor="middle" fill="#555">'
                f"{esc(f'{int(day[8:10])} {MONTHS[int(day[5:7]) - 1]}' if len(day) == 10 else day)}</text>"
            )

    for name, series, colour in (("p50", p50, "#2f6fdf"), ("p95", p95, "#c2410c")):
        runs, current = [], []
        for i, v in enumerate(series):
            if v is None:
                runs, current = [*runs, current] if current else runs, []
            else:
                current.append(i)
        runs += [current] if current else []
        for run in runs:
            d = " ".join(f"{'M' if k == 0 else 'L'}{x(i):.1f},{y(series[i]):.1f}" for k, i in enumerate(run))
            out.append(f'<path class="{name}" d="{d}" fill="none" stroke="{colour}" stroke-width="2.5"/>')
        for i, v in enumerate(series):
            if v is not None:
                tip = f"{_short_stage(rows[i].get('stage', ''), 80)} · {rows[i].get('date', '')} · {name} {_secs(v)}"
                out.append(
                    f'<circle class="{name}" cx="{x(i):.1f}" cy="{y(v):.1f}" r="3.5" fill="{colour}">'
                    f"<title>{esc(tip)}</title></circle>"
                )

    first = next((i for i, v in enumerate(p95) if v is not None), None)
    for i, label in ((first, "start"), (peak, "slowest"), (last, "now")):
        if i is not None and not (label == "start" and i in (peak, last)):
            anchor = "start" if i == 0 else "end" if i == len(rows) - 1 else "middle"
            out.append(
                f'<text class="value" x="{x(i):.1f}" y="{y(p95[i]) - 9:.1f}" text-anchor="{anchor}" '
                f'font-weight="bold" fill="#c2410c">{label}: {_secs(p95[i])}</text>'
            )

    lanes = [-1000.0, -1000.0, -1000.0]  # where the last note in each of three rows ends
    before = None
    for i, v in enumerate(p95):
        if v is None:
            continue
        if before is not None and i not in (peak, last) and abs(v - before) / before >= HISTORY_JUMP:
            text = _short_stage(rows[i].get("stage", ""))
            half = len(text) * 3.1  # about half the text's width at 11 px
            anchor, left_edge = "middle", x(i) - half
            if x(i) + half > width - right:
                anchor, left_edge = "end", x(i) - 2 * half
            elif left_edge < left:
                anchor, left_edge = "start", x(i)
            lane = next((k for k, end in enumerate(lanes) if end + 8 < left_edge), None)
            if lane is None:  # no free row: the point's hover text still names the change
                before = v
                continue
            lanes[lane] = left_edge + 2 * half
            note_y = top - 40 + lane * 13
            out += [
                (
                    f'<line x1="{x(i):.1f}" x2="{x(i):.1f}" y1="{note_y + 3}" y2="{y(v) - 5:.1f}" '
                    'stroke="#999" stroke-dasharray="2 3"/>'
                ),
                (
                    f'<text class="note" x="{x(i):.1f}" y="{note_y}" text-anchor="{anchor}" fill="#333">'
                    f"{esc(text)}</text>"
                ),
            ]
        before = v

    for k, (name, colour) in enumerate((("p50 (typical scan)", "#2f6fdf"), ("p95 (slowest 1 in 20)", "#c2410c"))):
        lx = left + k * 170
        out += [
            f'<rect x="{lx}" y="{height - 22}" width="12" height="12" fill="{colour}"/>',
            f'<text x="{lx + 17}" y="{height - 12}" fill="#333">{name}</text>',
        ]
    out.append("</svg>")
    return "\n".join(out)


def charts(
    data: Data,
    recognition: list[dict],
    tests_rows: list[dict],
    targets: dict,
    start: date,
    since: date,
    speed: list[dict] | None = None,
) -> dict[str, str]:
    steps = [(f"{i + 1}", r) for i, r in enumerate(recognition)]
    recall = {
        "Overall": [(s, float(r["recall_overall"])) for s, r in steps],
        **{
            VIEW_LABELS.get(view, view.title()): [
                (s, float(r[f"recall_{view}"])) for s, r in steps if r.get(f"recall_{view}")
            ]
            for view in VIEWS
        },
    }
    tests = {
        "Test functions": [
            (r["date"][5:], float(r["test_functions"])) for r in tests_rows if r["date"] >= since.isoformat()
        ]
    }
    weekly = period_rows(data, [], "weekly", start, since, date.max)[::-1]
    delivery = {
        "PRs merged": [(f"{w['first']:%d %b}", float(len(w["prs"]))) for w in weekly],
        "CI runs passed": [(f"{w['first']:%d %b}", float(sum(r["ok"] for r in w["runs"]))) for w in weekly],
        "Issues closed": [(f"{w['first']:%d %b}", float(w["issues"])) for w in weekly],
    }
    return {
        "recall.svg": svg_line(
            recall, "Recognition by view, at each matcher step", percent=True, target=targets.get("recall")
        ),
        "tests.svg": svg_line(tests, "Automated test functions on main, by day"),
        "delivery.svg": svg_line(delivery, "Delivery per week"),
        **({"speed.svg": speed_chart(speed, targets.get("scan_p50_ms"))} if speed else {}),
        **(
            {"speed-history.svg": history}
            if speed and (history := speed_history_chart(recognition, targets.get("p95_ms")))
            else {}
        ),
        **(
            {
                "suites.svg": svg_line(
                    weekly_tool_series(data.steps, "Tests", start, since), "Test suite time per week (s, median)"
                ),
                "lint.svg": svg_line(
                    weekly_tool_series(data.steps, "Lint", start, since), "Lint tool time per week (s, median)"
                ),
                "security.svg": svg_line(
                    weekly_tool_series(data.steps, "Security", start, since),
                    "Security tool time per week (s, median)",
                ),
            }
            if data.steps
            else {}
        ),
        "reliability.svg": svg_line(
            {
                "CI failure rate": [
                    (f"{w['first']:%d %b}", sum(not r["ok"] for r in w["runs"]) / len(w["runs"]))
                    for w in weekly
                    if w["runs"]
                ],
                "Flaky runs": [
                    (f"{w['first']:%d %b}", sum(r.get("flaky", False) for r in w["runs"]) / len(w["runs"]))
                    for w in weekly
                    if w["runs"]
                ],
            },
            "CI failure and flaky rate per week",
            percent=True,
            target=targets.get("ci_failure_rate"),
        ),
    }


def period_table(rows: list[dict], period: str) -> list[str]:
    out = [
        (
            "| Period | PRs merged | Lead time (median) | CI runs | CI passed | CI time (median) "
            "| Releases | Issues closed | Tests |"
        ),
        "|---|--:|--:|--:|--:|--:|--:|--:|--:|",
    ]
    for r in rows:
        lead = median([p["lead_hours"] for p in r["prs"] if p["kind"] != "Release"])
        passed = sum(run["ok"] for run in r["runs"])
        minutes = median([run["minutes"] for run in r["runs"] if run["ok"]])
        out.append(
            f"| {period_label(r['first'], period)} | {len(r['prs'])} | {fmt('lead_time', lead)} | {len(r['runs'])} | "
            f"{f'{passed / len(r["runs"]):.0%}' if r['runs'] else '—'} | {f'{minutes:.1f} min' if minutes else '—'} | "
            f"{r['releases']} | {r['issues']} | {r['tests'] if r['tests'] is not None else '—'} |"
        )
    if not rows:
        out.append("| No activity in this range | | | | | | | | |")
    return out


def tiles(names: list[str], values: dict, targets: dict) -> list[str]:
    head = "| " + " | ".join(LABELS[n][0] for n in names) + " |"
    line = "|" + "---|" * len(names)
    cells = "| " + " | ".join(f"**{fmt(n, values[n])}** {status(n, values[n], targets)}".strip() for n in names) + " |"
    return [head, line, cells]


def full_report(
    settings: dict,
    data: Data,
    recognition: list[dict],
    tests_rows: list[dict],
    values: dict,
    since: date,
    until: date,
    now: datetime,
) -> str:
    targets, sections = settings["targets"], settings["sections"]
    out = [
        "# ArtLens KPI report",
        "",
        (
            f"Updated {now:%d %b %Y, %H:%M} UTC by the KPI job · "
            f"covering {since:%d %b %Y} to {min(until, now.date()):%d %b %Y}."
        ),
        "What it shows is set in [settings.toml](settings.toml). 🟢 / 🔴 = on / off target.",
        "",
        *tiles(list(METRICS), values, targets),
        "",
    ]
    if sections["ceo"]:
        cap = targets.get("catalog")
        catalog = values["catalog"]
        out += [
            "## For the CEO",
            "",
            (
                f"- **Running cost:** ${settings['ceo'].get('monthly_cost_usd', 0):,} a month. "
                "Everything is free and runs locally."
            ),
            f"- **Catalog:** {fmt('catalog', catalog)} artworks indexed"
            + (f", {catalog / cap:.0%} of the {cap:,} cap." if catalog and cap else "."),
            (
                f"- **Recognition:** {fmt('recall', values['recall'])} of test photos recognised, "
                f"{fmt('wrong_matches', values['wrong_matches'])} wrong answers."
            ),
            f"- **Delivery:** {values['prs_merged']} changes merged, {values['releases']} releases.",
            "",
            "**Top risks**",
            "",
            *[f"{i}. {md(risk)}" for i, risk in enumerate(settings["ceo"].get("risks", []), 1)],
            "",
        ]
    if sections["product"]:
        out += [
            "## For product: recognition",
            "",
            "Each step is one change to the matcher. Synthetic test photos are generated from the catalog and flatter",
            "the matcher; real phone photos will replace them.",
            "",
            "![Recognition by view](recall.svg)",
            "",
            (
                "| Step | Date | Change | Artworks | Overall | Full | Angled | Screen | Partial | Zoomed "
                "| Cluttered | Old camera | Not sure | Wrong | Precision (answers) | No answer | p95 |"
            ),
            "|--:|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|",
        ]
        for i, r in enumerate(recognition, 1):
            pct = [
                f"{float(r[k]):.0%}" if r.get(k) else "—"
                for k in ("recall_overall", *[f"recall_{v}" for v in VIEWS], "not_sure_rate")
            ]
            out.append(
                f"| {i} | {r['date']} | {md(r['stage'])} | {int(float(r['indexed_artworks'])):,} | "
                + " | ".join(pct)
                + f" | {r['false_matches']} | "
                + (f"{float(r['precision']):.1%}" if r.get("precision") else "—")
                + (f" ({int(float(r['answered'])):,})" if r.get("precision") and r.get("answered") else "")
                + (f" {status('precision', float(r['precision']), targets)}".rstrip() if r.get("precision") else "")
                + " | "
                + (f"{float(r['rejection_rate']):.1%}" if r.get("rejection_rate") else "—")
                + f" | {f'{float(r["p95_ms"]):.0f} ms' if r.get('p95_ms') else '—'} |"
            )
        out.append("")
        out += hard_section(settings.get("_hard", []), targets)
        out += model_kpi.section(settings.get("_models", []))
    if sections["speed"]:
        out += speed_section(settings.get("_speed", []), targets, bool(settings.get("_speed_history")))
    if sections["api"]:
        out += api_section(settings["slo"], recognition, root_endpoints(settings), settings.get("_api_tests", 0))
        out += network_section(settings.get("_network", []))
    if sections["cto"]:
        out += [
            "## For the CTO: engineering health",
            "",
            "| DORA metric | Value | How it is measured |",
            "|---|--:|---|",
            f"| Release frequency | {values['releases']} | Published GitHub releases |",
            (
                f"| Lead time for changes | {fmt('lead_time', values['lead_time'])} "
                "| Pull request opened to merged, median |"
            ),
            (
                f"| Change failure rate | {fmt('change_failure_rate', values['change_failure_rate'])} "
                "| Share of CI runs on main that failed |"
            ),
            (
                f"| Time to recover | {fmt('recovery_time', values['recovery_time'])} "
                "| Failed CI run on main to the next passing one, median |"
            ),
            "",
            "![Test functions](tests.svg)",
            "",
        ]
    if sections["tools"]:
        out += tools_section(data, values, targets)
    if sections["delivery"]:
        out += ["## Delivery", "", "![Delivery per week](delivery.svg)", "", "**Milestones**", ""]
        out += ["| Milestone | Due | Closed | Open | Progress |", "|---|---|--:|--:|---|"]
        for m in data.milestones:
            total = m["open"] + m["closed"]
            share = m["closed"] / total if total else 0
            bar = "█" * round(share * 10) + "░" * (10 - round(share * 10))
            out.append(f"| {md(m['title'])} | {m['due'] or '—'} | {m['closed']} | {m['open']} | {bar} {share:.0%} |")
        out.append("")
    labels = {"daily": "Daily", "weekly": "Weekly", "biweekly": "Bi-weekly", "monthly": "Monthly"}
    for period in settings["periods"]:
        out += [f"## {labels[period]}", ""]
        out += period_table(period_rows(data, tests_rows, period, settings["project_start"], since, until), period)
        out.append("")
    out += [
        "## Definitions",
        "",
        "- **Recognition:** share of test photos answered with the right artwork.",
        '- **Wrong match:** a confident answer naming a different artwork. "Not sure" answers ask the user instead.',
        "- **CI pass rate:** completed CI runs that passed, on every branch.",
        "- **Lead time:** pull request opened to merged; release pull requests are left out.",
        (
            "- **Scan time (recognised):** server time of scans answered with a match (a wrong match counts too); "
            "misses are counted apart. The README tile and the before/after line use live phone sessions only."
        ),
        (
            "- **CI failure rate:** completed CI runs whose latest attempt failed. **Flaky:** passed only on a "
            "re-run of the same commit; GitHub keeps only the latest attempt, so a run never re-run is not counted."
        ),
        (
            "- **Test suites, summed time:** the median of each test step added up; "
            "jobs run in parallel, so CI itself is shorter."
        ),
        "- **Tool and suite time:** how long each CI step took, from GitHub's step timings.",
        "",
    ]
    return "\n".join(out)


HARD_VIEWS = {
    "glare": "Glare",
    "dim": "Dim light",
    "blur": "Blur",
    "steep": "Steep angle",
    "cutoff": "Cut off",
}


def hard_section(rows: list[dict], targets: dict) -> list[str]:
    """Precision and recall on the hard photos (#377), apart from the standard ones. Empty without a run."""
    if not rows:
        return []
    out = [
        "### Hard photos",
        "",
        "Generated photos in difficult gallery conditions, sent as the app sends them: reflections in the glass, dim",
        "light, a moving phone, 45 to 70 degrees from the side, or only a quarter to 60% of each side in view.",
        "They are never mixed with the figures above.",
        "",
        "| Step | Date | Change | Photos | Recognised | "
        + " | ".join(HARD_VIEWS.values())
        + " | Precision (answers) | Wrong | Wrong on unknown artworks | p95 |",
        "|--:|---|---|--:|--:|" + "--:|" * len(HARD_VIEWS) + "--:|--:|--:|--:|",
    ]

    def cell(row: dict, field: str, shape: str) -> str:
        return shape.format(float(row[field])) if row.get(field) else "—"

    for i, r in enumerate(rows, 1):
        shares = [cell(r, k, "{:.0%}") for k in ("recall_overall", *[f"recall_{v}" for v in HARD_VIEWS])]
        precision = "—"
        if r.get("precision"):
            mark = status("precision", float(r["precision"]), targets)
            answered = f" ({int(float(r['answered'])):,})" if r.get("answered") else ""
            precision = f"{float(r['precision']):.1%}{answered} {mark}".rstrip()
        unknown = "—"
        if r.get("unknown_queries") and r.get("false_matches_unknown"):
            unknown = f"{r['false_matches_unknown']} of {r['unknown_queries']}"
        out.append(
            f"| {i} | {r.get('date') or '—'} | {md(r.get('stage') or '—')} | {cell(r, 'queries', '{:,.0f}')} | "
            f"{' | '.join(shares)} | {precision} | {r.get('false_matches') or '—'} | {unknown} | "
            f"{cell(r, 'p95_ms', '{:.0f} ms')} |"
        )
    return [*out, ""]


def speed_section(rows: list[dict], targets: dict, history: bool = False) -> list[str]:
    """Every recorded test run's scan times, from docs/kpi/speed.csv."""
    if not rows:
        return []
    target = targets.get("scan_p50_ms")

    def ms(row: dict, name: str) -> str:
        return f"{int(float(row[name])):,} ms" if row.get(name) else "—"

    out = [
        "## Scan speed",
        "",
        (
            "Server time per scan, for every test run: live phone sessions (`artlens_ai.speed phone`), "
            "demos and evaluations (`eval --kpi`). Recognised and not-recognised scans are kept apart."
        ),
        "",
        "![Scan time](speed.svg)",
        "",
        *(["![Scan time since the start](speed-history.svg)", ""] if history else []),
        (
            "| Run | Date | Source | What was tested | Ref | Scans | Recognised p50 | p95 "
            "| Not recognised p50 | p95 | Slowest stages (median) |"
        ),
        "|--:|---|---|---|---|--:|--:|--:|--:|--:|---|",
    ]
    for i, r in enumerate(sorted(rows, key=lambda row: row["at"]), 1):
        stages = sorted(
            (
                pair
                for pair in (part.split(":") for part in r.get("stages_p50", "").split(","))
                if len(pair) == 2 and pair[1].isdigit()
            ),
            key=lambda pair: -int(pair[1]),
        )[:3]
        slowest = md(", ".join(f"{n} {v} ms" for n, v in stages)) or "—"
        p50 = ms(r, "match_p50_ms")
        if r.get("match_p50_ms") and target is not None:
            p50 += " 🟢" if float(r["match_p50_ms"]) <= target else " 🔴"
        out.append(
            f"| {i} | {md(r.get('date', ''))} | {md(r.get('source', ''))} | {md(r.get('what_changed', ''))} "
            f"| {md(r.get('ref', ''))} | {md(r.get('scans', ''))} ({md(r.get('matched', ''))} recognised) "
            f"| {p50} | {ms(r, 'match_p95_ms')} "
            f"| {ms(r, 'miss_p50_ms')} | {ms(r, 'miss_p95_ms')} | {slowest} |"
        )
    comparison = before_after(rows)
    if comparison:
        out += ["", comparison]
    return [*out, ""]


def tools_section(data: Data, values: dict, targets: dict) -> list[str]:
    """How long each CI tool and test suite takes, and how often it fails."""
    stats = tool_stats(data.steps)
    minutes = sorted(r["minutes"] for r in data.runs if r["ok"])
    out = [
        "## CI tools and tests",
        "",
        (
            f"From the last {data.timed_runs} CI runs' step timings. CI failure rate "
            f"{fmt('ci_failure_rate', values['ci_failure_rate'])}, "
            f"flaky runs {fmt('flaky_rate', values['flaky_rate'])}, "
            f"passing pipeline median {f'{statistics.median(minutes):.1f} min' if minutes else '—'}."
        ),
        "",
    ]
    if not stats:
        return [*out, "No step timings yet.", ""]
    out += [
        "![Test suite time](suites.svg)",
        "",
        "![Lint tool time](lint.svg)",
        "",
        "![Security tool time](security.svg)",
        "",
        "![CI failure and flaky rate](reliability.svg)",
        "",
        "| Group | Tool or suite | Runs | Failed | Median | p95 | Slowest | Latest |",
        "|---|---|--:|--:|--:|--:|--:|---|",
    ]
    for r in stats:
        out.append(
            f"| {r['group']} | {md(r['tool'])} | {r['runs']} | {r['fail_rate']:.0%} | {_seconds(r['median_s'])} "
            f"| {_seconds(r['p95_s'])} | {_seconds(r['max_s'])} | {'✅' if r['latest_ok'] else '❌'} |"
        )
    return [*out, ""]


def root_endpoints(settings: dict) -> list[tuple[str, str]]:
    return settings.get("_endpoints", [])


def network_section(rows: list[dict]) -> list[str]:
    """Scan times over throttled 2G, 3G and 4G, from docs/kpi/network.csv (latest day only)."""
    if not rows:
        return []
    latest = max(r["date"] for r in rows)
    out = [
        "### Weak networks",
        "",
        (
            f"Real scans through a throttled connection on {latest} "
            "(`.github/scripts/network_timing.py`): photo sent, matched, and the small result image shown."
        ),
        "",
        "| Network | Speed down / up | Delay | Photo | Scan (median) | Photo to result | Target | Failed |",
        "|---|--:|--:|--:|--:|--:|--:|--:|",
    ]
    for r in rows:
        if r["date"] != latest:
            continue
        target = f"{float(r['target_s']):g} s {'✅' if r['met'] == 'yes' else '❌'}" if r.get("target_s") else "—"
        scan = f"{float(r['scan_p50_s']):.1f} s" if r.get("scan_p50_s") else "—"
        total = f"{float(r['total_p50_s']):.1f} s" if r.get("total_p50_s") else "—"
        out.append(
            f"| {md(r['profile'])} | {int(r['down_kbps']):,} / {int(r['up_kbps']):,} kbit/s | {r['rtt_ms']} ms "
            f"| {r['upload_kb']} KB | {scan} | {total} | {target} | {r['failed']} |"
        )
    return [*out, ""]


def api_section(slo: dict, recognition: list[dict], routes: list[tuple[str, str]], api_tests: int) -> list[str]:
    """API KPIs against the SLO targets. Live figures need a deployed API; until then they say so."""
    last = recognition[-1] if recognition else {}
    p95 = _num(last.get("p95_ms"))
    p50 = _num(last.get("p50_ms"))
    target = slo.get("scan_p95_ms")
    not_live = "Not measured yet: needs the deployed API"

    def check(value: float | None, limit: float | None) -> str:
        if value is None or limit is None:
            return ""
        return "🟢" if value <= limit else "🔴"

    rows = [
        (
            "Scan time, p95",
            f"≤ {target:,} ms" if target else "—",
            f"{p95:,.0f} ms {check(p95, target)}" if p95 else "—",
            "Server-side, from the latest evaluation run",
        ),
        ("Scan time, p50", "—", f"{p50:,.0f} ms" if p50 else "—", "Server-side, from the latest evaluation run"),
        (
            "Availability",
            f"{slo['availability']:.1%}" if slo.get("availability") else "—",
            not_live,
            "Share of minutes /health answers",
        ),
        (
            "Server error rate",
            f"≤ {slo['error_rate']:.1%}" if slo.get("error_rate") else "—",
            not_live,
            "5xx responses / all responses",
        ),
        (
            "Rate-limited requests",
            f"≤ {slo['rate_limited']:.1%}" if slo.get("rate_limited") else "—",
            not_live,
            "429 responses / all scans",
        ),
    ]
    out = [
        "## API",
        "",
        f"{len(routes)} endpoints, {api_tests} API tests. These are internal targets (SLOs). An SLA, a promise to",
        "paying customers, comes only once the app is live.",
        "",
        "| Endpoint | Method |",
        "|---|---|",
        *[f"| `{re.sub(r'[`|]', '', route)}` | {method} |" for method, route in routes],
        "",
        "| Measure | Target (SLO) | Now | How it is measured |",
        "|---|---|---|---|",
        *[f"| {a} | {b} | {c} | {d} |" for a, b, c, d in rows],
        "",
    ]
    return out


def readme_block(settings: dict, values: dict, now: datetime) -> str:
    names = settings["readme_metrics"]
    live = "[live numbers](https://image-regonization.vercel.app/dashboard)"
    report = "[full report](docs/kpi/README.md)"
    lines = [
        START_MARK,
        "## KPIs",
        "",
        f"Updated after each merge to main · last run {now:%d %b %Y, %H:%M} UTC · {report} · {live}",
        "",
    ]
    if names:
        lines += [*tiles(names, values, settings["targets"]), ""]
    if settings["sections"]["product"]:
        lines += ["![Recognition by view](docs/kpi/recall.svg)", ""]
        if settings.get("_models"):
            lines += ["**Models under test** · [compare them](https://image-regonization.vercel.app/models)", ""]
            lines += [*model_kpi.table(settings["_models"]), ""]
        if model_kpi.missed_chart(settings.get("_models", [])):
            lines += ["![Photos missed by each model](docs/kpi/models.svg)", ""]
        lines += model_kpi.averages(settings.get("_models", []), "docs/kpi/model-times.svg")
    if settings["sections"]["speed"] and settings.get("_speed"):
        lines += ["![Scan time](docs/kpi/speed.svg)", ""]
    if settings["sections"]["speed"] and settings.get("_speed_history"):
        lines += ["![Scan time since the start](docs/kpi/speed-history.svg)", ""]
    if settings["sections"]["tools"] and settings.get("_has_steps"):
        lines += [
            "![Test suite time](docs/kpi/suites.svg)",
            "",
            "![CI failure and flaky rate](docs/kpi/reliability.svg)",
            "",
        ]
    if settings["sections"]["delivery"]:
        lines += ["![Delivery per week](docs/kpi/delivery.svg)", ""]
    lines.append(END_MARK)
    return "\n".join(lines)


def replace_block(readme: str, block: str) -> str:
    """Swap the KPI block in; append it before the first `## ` heading after the intro if missing."""
    pattern = re.compile(re.escape(START_MARK) + r".*?" + re.escape(END_MARK), re.DOTALL)
    if pattern.search(readme):
        return pattern.sub(lambda _: block, readme, count=1)
    anchor = readme.find("\n## ")
    if anchor == -1:
        return readme.rstrip("\n") + "\n\n" + block + "\n"
    return readme[: anchor + 1] + block + "\n\n" + readme[anchor + 1 :]


# ---------- website dashboard data ----------

RELEASE_TAG = re.compile(r"v?\d+\.\d+\.\d+")
# Labels on the public dashboard: plain words, numbers and light punctuation only.
SAFE_LABEL = re.compile(r"[\w .,:;()#'/+\-→–]*")
# URLs, Windows or home/absolute paths, and e-mail addresses are never published.
UNSAFE_LABEL = re.compile(r"://|\\|(?:^|\s)[~/]|@")
LABEL_LIMIT = 160


def _finite(value: float | None) -> float | None:
    """None for NaN or infinity, which json.dumps would write as invalid JSON."""
    return value if value is not None and math.isfinite(value) else None


def _label(value: str | None) -> str:
    """A free-text cell made safe to publish: blank unless it is plain text, cut to LABEL_LIMIT."""
    text = " ".join((value or "").split())
    if not SAFE_LABEL.fullmatch(text) or UNSAFE_LABEL.search(text):
        return ""
    return text if len(text) <= LABEL_LIMIT else text[: LABEL_LIMIT - 1].rstrip() + "…"


def _pick(rows: list[dict], numbers: tuple[str, ...], texts: tuple[str, ...] = ()) -> list[dict]:
    """Only the named columns of rows that have a date; numbers parsed, blanks as null."""
    picked = []
    for row in rows:
        if not row.get("date"):
            continue
        item: dict = {"date": row["date"]}
        item |= {name: _finite(_num(row.get(name))) for name in numbers}
        item |= {name: _label(row.get(name)) for name in texts}
        picked.append(item)
    return picked


def quality_counts(data: Data) -> dict[str, dict[str, int]]:
    """How many recent CI runs, test suites, Playwright runs and security scans passed. Counts only:
    never which one failed or why. Suites and scans are those of the runs whose steps were fetched (MAX_JOB_RUNS)."""
    results = {
        "runs": [run["ok"] for run in data.runs[-MAX_JOB_RUNS:]],
        "tests": [
            step["ok"]
            for step in data.steps
            if step["group"] == "Tests" and step["tool"] not in (COVERAGE_MERGE, PLAYWRIGHT)
        ],
        "playwright": [step["ok"] for step in data.steps if step["tool"] == PLAYWRIGHT],
        "security": [step["ok"] for step in data.steps if step["group"] == "Security"],
    }
    return {name: {"passed": sum(oks), "total": len(oks)} for name, oks in results.items()}


def dashboard_json(
    data: Data,
    recognition: list[dict],
    speed: list[dict],
    tests_rows: list[dict],
    now: datetime,
    models: list[dict] | None = None,
) -> str:
    """website/data/kpi.json for the public dashboard (#300): aggregate KPIs from an allow-list of
    columns. Free-text labels are published only when they are plain text (see _label). Releases
    are in date order; versions break ties within a day."""
    payload = {
        "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "speed": _pick(speed, ("scans", "all_p50_ms", "all_p95_ms"), ("at", "source", "what_changed")),
        "recognition": _pick(
            recognition,
            (
                "indexed_artworks",
                "queries",
                "recall_overall",
                *(f"recall_{v}" for v in VIEWS),
                "false_matches",
                "p50_ms",
                "p95_ms",
            ),
            ("at", "stage"),
        ),
        "tests": _pick(tests_rows, ("test_functions",)),
        "releases": sorted(
            ({"tag": r["tag"], "date": r["day"].isoformat()} for r in data.releases if RELEASE_TAG.fullmatch(r["tag"])),
            key=lambda r: (r["date"], tuple(int(part) for part in r["tag"].lstrip("v").split("."))),
        ),
        "models": models or [],
        "quality": quality_counts(data),
    }
    return json.dumps(payload, indent=1, ensure_ascii=False, allow_nan=False) + "\n"


# ---------- main ----------


def build(
    settings: dict,
    raw: dict,
    root: Path,
    now: datetime,
    since: date | None = None,
    until: date | None = None,
    period: str | None = None,
) -> dict[Path, str]:
    """Every file the report writes, as {path: text}. Pure apart from reading the repository."""
    if period:
        if period not in PERIODS:
            raise SettingsError(f"period must be one of {', '.join(PERIODS)}")
        settings = settings | {"periods": [period]}
    kpi_dir = root / "docs" / "kpi"
    until = until or now.date()
    since = since or max(settings["project_start"], until - timedelta(days=settings["history_days"] - 1))
    if since > until:
        raise SettingsError("--since must be on or before --until")
    data = shape(raw)
    tests_now, lines_now = count_tests(root)
    tests_rows = upsert_daily(
        read_csv(kpi_dir / "tests.csv"),
        [{"date": now.date().isoformat(), "test_functions": str(tests_now), "source_lines": str(lines_now)}],
        ("date",),
    )
    milestone_rows = upsert_daily(
        read_csv(kpi_dir / "milestones.csv"),
        [
            {
                "date": now.date().isoformat(),
                "milestone": m["title"],
                "open": str(m["open"]),
                "closed": str(m["closed"]),
            }
            for m in data.milestones
        ],
        ("date", "milestone"),
    )
    recognition = read_csv(kpi_dir / "recognition.csv")
    speed = read_csv(kpi_dir / "speed.csv")
    values = headline(data, recognition, tests_now, speed)
    try:
        models = model_kpi.payload(model_kpi.load(kpi_dir / "models"))
    except (model_kpi.ModelError, KeyError, ValueError) as error:
        raise SettingsError(f"docs/kpi/models: {type(error).__name__}: {error}") from error
    settings = settings | {
        "_models": models,
        "_endpoints": endpoints(root),
        "_api_tests": count_api_tests(root),
        "_network": read_csv(kpi_dir / "network.csv"),
        "_speed": speed,
        "_hard": read_csv(kpi_dir / "hard-cases.csv"),
        "_speed_history": bool(speed) and speed_history_chart(recognition) is not None,
        "_has_steps": bool(data.steps),
    }
    files = {
        kpi_dir / name: svg
        for name, svg in charts(
            data, recognition, tests_rows, settings["targets"], settings["project_start"], since, speed
        ).items()
    }
    if chart := model_kpi.missed_chart(models):
        files[kpi_dir / "models.svg"] = chart
    if chart := model_kpi.average_chart(models):
        files[kpi_dir / "model-times.svg"] = chart
    files[kpi_dir / "README.md"] = full_report(settings, data, recognition, tests_rows, values, since, until, now)
    files[root / "website" / "data" / "kpi.json"] = dashboard_json(data, recognition, speed, tests_rows, now, models)
    # Shown on the website when GitHub can't be reached. An unreadable changelog never empties it.
    if releases := release_notes.updates((root / "CHANGELOG.md").read_text(encoding="utf-8")):
        files[root / "website" / "data" / "updates.json"] = release_notes.as_json(releases)
    files[root / "README.md"] = replace_block((root / "README.md").read_text(), readme_block(settings, values, now))
    return files | {"__tests__": tests_rows, "__milestones__": milestone_rows}  # type: ignore[dict-item]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--period", choices=PERIODS, help="show only this period's table")
    parser.add_argument("--since", type=date.fromisoformat, help="first day, YYYY-MM-DD")
    parser.add_argument("--until", type=date.fromisoformat, help="last day, YYYY-MM-DD")
    arguments = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("GH_TOKEN (or GITHUB_TOKEN) and GITHUB_REPOSITORY must be set", file=sys.stderr)
        return 2
    try:
        settings = load_settings(KPI_DIR / "settings.toml")
        outputs = build(
            settings, fetch(repo, token), ROOT, datetime.now(UTC), arguments.since, arguments.until, arguments.period
        )
    except SettingsError as error:
        print(f"KPI settings or data: {error}", file=sys.stderr)
        return 1
    write_csv(KPI_DIR / "tests.csv", outputs.pop("__tests__"), ["date", "test_functions", "source_lines"])
    write_csv(KPI_DIR / "milestones.csv", outputs.pop("__milestones__"), ["date", "milestone", "open", "closed"])
    for path, text in outputs.items():
        path.write_text(text)
    print(f"KPI report written: {len(outputs)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
