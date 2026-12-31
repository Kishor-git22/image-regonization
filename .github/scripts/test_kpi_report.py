import html
import json
import re
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import kpi_report as kpi
import pytest

REAL_SETTINGS = Path(__file__).resolve().parents[2] / "docs" / "kpi" / "settings.toml"
NOW = datetime(2026, 11, 12, 6, 0, tzinfo=UTC)


def _settings(tmp_path: Path, text: str) -> dict:
    path = tmp_path / "settings.toml"
    path.write_text(text)
    return kpi.load_settings(path)


def _raw() -> dict:
    """A small GitHub history: two merged PRs, one closed unmerged, CI runs with a failure on main."""
    return {
        "pulls": [
            {"merged_at": "2026-11-10T11:00:00Z", "created_at": "2026-11-10T10:00:00Z",
             "title": "feat: visual words", "user": {"login": "dev"}},
            {"merged_at": "2026-11-11T12:00:00Z", "created_at": "2026-11-11T09:00:00Z",
             "title": "fix(api): headers", "user": {"login": "dev"}},
            {"merged_at": None, "created_at": "2026-11-11T09:00:00Z",
             "title": "feat: dropped", "user": {"login": "dev"}},
        ],
        "runs": [
            {"status": "completed", "conclusion": "failure", "run_started_at": "2026-11-10T10:00:00Z",
             "created_at": "2026-11-10T10:00:00Z", "updated_at": "2026-11-10T10:02:00Z",
             "head_branch": "main", "event": "push"},
            {"status": "completed", "conclusion": "success", "run_started_at": "2026-11-10T12:00:00Z",
             "created_at": "2026-11-10T12:00:00Z", "updated_at": "2026-11-10T12:03:00Z",
             "head_branch": "main", "event": "push"},
            {"status": "completed", "conclusion": "cancelled", "run_started_at": "2026-11-11T12:00:00Z",
             "created_at": "2026-11-11T12:00:00Z", "updated_at": "2026-11-11T12:01:00Z",
             "head_branch": "x", "event": "pull_request"},
            {"status": "in_progress", "conclusion": None, "run_started_at": "2026-11-12T05:00:00Z",
             "created_at": "2026-11-12T05:00:00Z", "updated_at": "2026-11-12T05:01:00Z",
             "head_branch": "main", "event": "push"},
        ],
        "issues": [{"closed_at": "2026-11-11T13:00:00Z"}, {"closed_at": None}],
        "milestones": [
            {"title": "Week 1 | <b>CI</b>", "due_on": "2026-11-18T00:00:00Z", "open_issues": 1, "closed_issues": 3},
        ],
        "releases": [{"tag_name": "v1.0.0", "published_at": "2026-11-11T11:00:00Z"}],
    }  # fmt: skip


CHANGELOG = """# Changelog

## [1.1.0](https://x.test/compare) (2026-11-12)


### Features

* **app:** scan “faster” ([#7](https://x.test/7)) ([abcdef1](https://x.test/c))
"""


def _repo(tmp_path: Path) -> Path:
    """A minimal repository layout the report can read."""
    (tmp_path / "docs" / "kpi").mkdir(parents=True)
    (tmp_path / "backend" / "artlens_api").mkdir(parents=True)
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    (tmp_path / "ai" / "artlens_ai").mkdir(parents=True)
    (tmp_path / "ai" / "tests").mkdir(parents=True)
    (tmp_path / ".github" / "scripts").mkdir(parents=True)
    (tmp_path / "backend" / "artlens_api" / "main.py").write_text(
        '@app.get("/health")\ndef health():\n    return 1\n\n@app.post("/v1/scan")\ndef scan():\n    return 2\n'
    )
    (tmp_path / "backend" / "tests" / "test_api.py").write_text("def test_a():\n    pass\n\ndef helper():\n    pass\n")
    (tmp_path / "ai" / "tests" / "test_ai.py").write_text("def test_b():\n    pass\n\nasync def test_c():\n    pass\n")
    (tmp_path / "README.md").write_text("# Project\n\nIntro.\n\n## Status\n\nText.\n")
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG)
    (tmp_path / "docs" / "kpi" / "recognition.csv").write_text(
        "at,date,stage,what_changed,indexed_artworks,queries,match_inliers,recall_overall,recall_full,"
        "recall_angled,recall_screen,recall_partial,recall_zoomed,not_sure_rate,false_matches,p50_ms,p95_ms,evidence\n"
        "2026-11-10T07:00:00Z,2026-11-10,Baseline,first,1000,100,40,0.5,1.0,0.6,0.7,0.3,0.0,,2,40,150,run\n"
        "2026-11-12T07:00:00Z,2026-11-12,Better | words,second,10000,400,40,"
        "0.73,0.99,0.95,0.88,0.68,0.16,0.05,0,30,78,run\n"
    )
    return tmp_path


# ---------- settings ----------


def test_the_committed_settings_file_is_valid():
    settings = kpi.load_settings(REAL_SETTINGS)
    assert settings["periods"] == ["daily", "weekly", "biweekly", "monthly"]
    assert all(settings["sections"].values())


def test_defaults_apply_when_settings_are_empty(tmp_path):
    settings = _settings(tmp_path, "")
    assert settings["periods"] == list(kpi.PERIODS)
    assert settings["history_days"] == 90
    assert settings["readme_metrics"] == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('periods = ["hourly"]', "periods"),
        ("periods = []", "periods"),
        ('readme_metrics = ["revenue"]', "readme_metrics"),
        ("[sections]\nfinance = true", "sections"),
        ("history_days = 0", "history_days"),
        ("history_days = 99999", "history_days"),
        ('history_days = "ninety"', "history_days"),
        ('project_start = "monday"', "project_start"),
    ],
)
def test_unknown_or_bad_settings_are_rejected(tmp_path, text, message):
    with pytest.raises(kpi.SettingsError, match=message):
        _settings(tmp_path, text)


# ---------- periods ----------


@pytest.mark.parametrize(
    ("period", "day", "first"),
    [
        ("daily", date(2026, 11, 12), date(2026, 11, 12)),
        ("weekly", date(2026, 11, 15), date(2026, 11, 9)),  # a Sunday belongs to the week from Monday
        ("weekly", date(2026, 11, 16), date(2026, 11, 16)),
        ("biweekly", date(2026, 11, 22), date(2026, 11, 9)),
        ("biweekly", date(2026, 11, 23), date(2026, 11, 23)),
        ("monthly", date(2026, 11, 30), date(2026, 11, 1)),
    ],
)
def test_days_fall_into_the_right_period(period, day, first):
    assert kpi.bucket(day, period, date(2026, 11, 9)) == first


def test_period_labels_name_the_whole_range():
    assert kpi.period_label(date(2026, 11, 9), "weekly") == "09 Nov – 15 Nov"
    assert kpi.period_label(date(2026, 11, 9), "biweekly") == "09 Nov – 22 Nov"
    assert kpi.period_label(date(2026, 11, 1), "monthly") == "Nov 2026"


# ---------- GitHub data ----------


def test_only_the_github_api_is_ever_called():
    with pytest.raises(ValueError, match="GitHub API"):
        kpi._get("https://example.com/repos/a/b", "token")
    with pytest.raises(ValueError, match="GitHub API"):
        kpi._get("http://api.github.com/repos/a/b", "token")


@pytest.mark.parametrize("repo", ["a", "a/b/c", "a/b?x=1", "../b", ""])
def test_a_malformed_repository_name_is_rejected(repo):
    with pytest.raises(ValueError, match="owner/name"):
        kpi.fetch(repo, "token")


@pytest.mark.parametrize(
    ("title", "user", "kind"),
    [
        ("feat(ai): words", "dev", "Feature"),
        ("fix: bug", "dev", "Fix"),
        ("docs: readme", "dev", "Docs"),
        ("ci: cache", "dev", "CI / tooling"),
        ("chore: release 1.1.0", "release-bot", "Release"),
        ("Bump uv", "dependabot[bot]", "Dependency update"),
        ("No prefix at all", "dev", "Other"),
    ],
)
def test_pull_requests_are_sorted_by_kind(title, user, kind):
    assert kpi.pr_kind(title, user) == kind


def test_only_merged_prs_and_finished_runs_count():
    data = kpi.shape(_raw())
    assert len(data.prs) == 2
    assert [p["lead_hours"] for p in data.prs] == [1.0, 3.0]
    assert len(data.runs) == 2  # cancelled and in-progress runs are left out
    assert len(data.issues) == 1
    assert data.milestones[0]["closed"] == 3


def test_headline_figures():
    values = kpi.headline(kpi.shape(_raw()), [{"recall_overall": "0.73", "false_matches": "0"}], 196)
    assert values["recall"] == 0.73
    assert values["wrong_matches"] == 0
    assert values["tests"] == 196
    assert values["ci_pass_rate"] == 0.5
    assert values["lead_time"] == 2.0
    assert values["change_failure_rate"] == 0.5
    assert values["recovery_time"] == 2.0
    assert values["p95_ms"] is None  # missing in the row, shown as a dash


def test_headline_with_no_history_shows_nothing_instead_of_failing():
    empty = kpi.shape({"pulls": [], "runs": [], "issues": [], "milestones": [], "releases": []})
    values = kpi.headline(empty, [], 0)
    assert values["recall"] is None
    assert values["ci_pass_rate"] is None
    assert values["lead_time"] is None
    assert kpi.fmt("recall", values["recall"]) == "—"


def test_recovery_is_measured_from_the_first_failure_to_the_next_pass():
    start = datetime(2026, 11, 10, tzinfo=UTC)
    runs = [
        {"at": start, "ok": False, "main": True},
        {"at": start + timedelta(hours=1), "ok": False, "main": True},
        {"at": start + timedelta(hours=2), "ok": False, "main": False},
        {"at": start + timedelta(hours=4), "ok": True, "main": True},
        {"at": start + timedelta(hours=5), "ok": False, "main": True},
    ]
    assert kpi.recovery_hours(runs) == [4.0]  # the last failure has not recovered yet


# ---------- formatting ----------


def test_targets_turn_figures_green_or_red():
    targets = {"recall": 0.8, "p95_ms": 1500, "lead_time_hours": 24}
    assert kpi.status("recall", 0.9, targets) == "🟢"
    assert kpi.status("recall", 0.7, targets) == "🔴"
    assert kpi.status("p95_ms", 2000, targets) == "🔴"
    assert kpi.status("lead_time", 1, targets) == "🟢"
    assert kpi.status("tests", 200, targets) == ""  # no target
    assert kpi.status("recall", None, targets) == ""


def test_short_lead_times_read_in_minutes():
    assert kpi.fmt("lead_time", 0.05) == "3 min"
    assert kpi.fmt("lead_time", 2.5) == "2.5 h"


def test_text_from_github_cannot_break_a_table_or_inject_html():
    assert kpi.md("a | b") == "a \\| b"
    assert kpi.md("<script>x</script>") == "\\<script\\>x\\</script\\>"
    assert kpi.md("[link](http://x)") == "\\[link\\](http://x)"
    assert kpi.md("two\nlines") == "two lines"


def test_chart_titles_and_labels_are_escaped():
    svg = kpi.svg_line({"<b>": [("<x>", 1.0)]}, "<script>")
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")


# ---------- README block ----------


def test_the_block_is_inserted_before_the_first_section_when_missing():
    block = f"{kpi.START_MARK}\nKPIs\n{kpi.END_MARK}"
    updated = kpi.replace_block("# Title\n\nIntro.\n\n## Status\n", block)
    assert updated.index(kpi.START_MARK) < updated.index("## Status")
    assert updated.startswith("# Title\n\nIntro.")


def test_the_block_is_replaced_in_place_and_nothing_else_changes():
    readme = f"# T\n\nbefore\n\n{kpi.START_MARK}\nold\n{kpi.END_MARK}\n\nafter\n"
    block = f"{kpi.START_MARK}\nnew\n{kpi.END_MARK}"
    updated = kpi.replace_block(readme, block)
    assert updated == f"# T\n\nbefore\n\n{block}\n\nafter\n"
    assert kpi.replace_block(updated, block) == updated  # running twice changes nothing


def test_a_readme_with_no_sections_gets_the_block_at_the_end():
    block = f"{kpi.START_MARK}\nx\n{kpi.END_MARK}"
    assert kpi.replace_block("# Only a title\n", block).endswith(block + "\n")


def test_rows_for_the_same_day_are_replaced_not_duplicated():
    old = [{"date": "2026-11-11", "n": "1"}, {"date": "2026-11-12", "n": "2"}]
    rows = kpi.upsert_daily(old, [{"date": "2026-11-12", "n": "3"}], ("date",))
    assert rows == [{"date": "2026-11-11", "n": "1"}, {"date": "2026-11-12", "n": "3"}]
    assert old[1]["n"] == "2"  # the input list is not changed


# ---------- the whole report ----------


def test_the_full_report_from_a_small_repository(tmp_path):
    root = _repo(tmp_path)
    settings = kpi.load_settings(REAL_SETTINGS)
    files = kpi.build(settings, _raw(), root, NOW)

    report = files[root / "docs" / "kpi" / "README.md"]
    readme = files[root / "README.md"]
    assert "[live numbers](https://image-regonization.vercel.app/dashboard)" in readme
    for heading in ("## For the CEO", "## For product", "## API", "## For the CTO", "## Delivery", "## Weekly"):
        assert heading in report
    assert "Better \\| words" in report  # the stage name is escaped
    assert "Week 1 \\| \\<b\\>CI\\</b\\>" in report  # so is the milestone title
    assert "`/v1/scan` | POST" in report
    assert "2 endpoints, 1 API tests" in report
    assert "Not measured yet" in report  # live SLOs are never invented
    assert "**73%** 🔴" in readme and "**0** 🟢" in readme
    assert readme.index(kpi.START_MARK) < readme.index("## Status")
    assert {p.name for p in files if isinstance(p, Path)} >= {"recall.svg", "tests.svg", "delivery.svg"}
    assert files["__tests__"][-1] == {"date": "2026-11-12", "test_functions": "3", "source_lines": "6"}
    assert files["__milestones__"][0]["closed"] == "3"


def test_turning_a_section_off_removes_it(tmp_path):
    root = _repo(tmp_path)
    settings = kpi.load_settings(REAL_SETTINGS)
    settings = settings | {"sections": {**settings["sections"], "ceo": False, "api": False}}
    report = kpi.build(settings, _raw(), root, NOW)[root / "docs" / "kpi" / "README.md"]
    assert "## For the CEO" not in report
    assert "## API" not in report
    assert "## For the CTO" in report


def test_a_one_off_range_and_period(tmp_path):
    root = _repo(tmp_path)
    settings = kpi.load_settings(REAL_SETTINGS)
    report = kpi.build(settings, _raw(), root, NOW, date(2026, 11, 11), date(2026, 11, 11), "daily")[
        root / "docs" / "kpi" / "README.md"
    ]
    assert "## Daily" in report and "## Weekly" not in report
    assert "Wed 11 Nov" in report and "Tue 10 Nov" not in report


def test_a_backwards_range_is_rejected(tmp_path):
    root = _repo(tmp_path)
    settings = kpi.load_settings(REAL_SETTINGS)
    with pytest.raises(kpi.SettingsError, match="since"):
        kpi.build(settings, _raw(), root, NOW, date(2026, 11, 12), date(2026, 11, 1))


def test_the_script_refuses_to_run_without_a_token(monkeypatch, capsys):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "a/b")
    assert kpi.main([]) == 2
    assert "GH_TOKEN" in capsys.readouterr().err


def _run(conclusion: str, branch: str) -> dict:
    return {"status": "completed", "conclusion": conclusion, "run_started_at": "2026-11-12T10:00:00Z",
            "created_at": "2026-11-12T10:00:00Z", "updated_at": "2026-11-12T10:01:00Z",
            "head_branch": branch, "event": "pull_request"}  # fmt: skip


def test_release_bot_runs_do_not_count_towards_the_ci_pass_rate():
    raw = _raw()
    raw["runs"] = [_run("success", "feat/x"), _run("failure", "release-please--branches--main--components--artlens")]
    data = kpi.shape(raw)
    assert len(data.runs) == 1
    assert kpi.headline(data, [], 0)["ci_pass_rate"] == 1.0


def test_a_real_failure_still_lowers_the_ci_pass_rate():
    raw = _raw()
    raw["runs"] = [_run("success", "feat/x"), _run("failure", "fix/y")]
    assert kpi.headline(kpi.shape(raw), [], 0)["ci_pass_rate"] == 0.5


def test_the_network_section_shows_the_latest_day_with_targets():
    rows = [
        {"date": "2026-11-12", "profile": "old", "down_kbps": "1", "up_kbps": "1", "rtt_ms": "1", "upload_kb": "1",
         "scan_p50_s": "1", "total_p50_s": "1", "target_s": "", "met": "", "failed": "0"},
        {"date": "2026-11-13", "profile": "2G / EDGE", "down_kbps": "150", "up_kbps": "100", "rtt_ms": "500",
         "upload_kb": "117", "scan_p50_s": "11.83", "total_p50_s": "14.38", "target_s": "12.0", "met": "no",
         "failed": "0"},
        {"date": "2026-11-13", "profile": "3G", "down_kbps": "1000", "up_kbps": "500", "rtt_ms": "200",
         "upload_kb": "55", "scan_p50_s": "", "total_p50_s": "", "target_s": "4.0", "met": "no", "failed": "10"},
    ]  # fmt: skip
    text = "\n".join(kpi.network_section(rows))
    assert "| 2G / EDGE | 150 / 100 kbit/s | 500 ms | 117 KB | 11.8 s | 14.4 s | 12 s ❌ | 0 |" in text
    assert "| 3G | 1,000 / 500 kbit/s | 200 ms | 55 KB | — | — | 4 s ❌ | 10 |" in text
    assert "| old |" not in text


def test_no_network_runs_means_no_network_section():
    assert kpi.network_section([]) == []


# ---------- scan speed, CI tools and tests ----------


def _step(name: str, start: str, seconds: int, conclusion: str = "success") -> dict:
    began = datetime.fromisoformat(start.replace("Z", "+00:00"))
    return {
        "name": name,
        "conclusion": conclusion,
        "started_at": start,
        "completed_at": (began + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z"),
    }


def _jobs() -> dict:
    """Two CI runs: ruff and the ai tests in both, a failed ai test run, mobile lint and npm audit once."""
    return {
        1: [
            {"name": "2 · Lint & format", "steps": [
                _step("Set up job", "2026-11-10T10:00:00Z", 2),
                _step("Formatting", "2026-11-10T10:00:05Z", 4),
                _step("Lint", "2026-11-10T10:00:10Z", 6),
            ]},
            {"name": "4 · Tests", "steps": [_step("Test ai", "2026-11-10T10:01:00Z", 100, "failure")]},
        ],
        2: [
            {"name": "2 · Lint & format", "steps": [
                _step("Formatting", "2026-11-10T12:00:05Z", 2),
                _step("Lint", "2026-11-10T12:00:10Z", 8, "skipped"),
            ]},
            {"name": "4 · Tests", "steps": [_step("Test ai", "2026-11-10T12:01:00Z", 60)]},
            {"name": "4 · Mobile app", "steps": [
                _step("Lint", "2026-11-10T12:02:00Z", 20),
                _step("Dependency audit", "2026-11-10T12:03:00Z", 5, "cancelled"),
            ]},
        ],
    }  # fmt: skip


SPEED_CSV = (
    "at,date,source,what_changed,ref,scans,matched,match_p50_ms,match_p95_ms,miss_p50_ms,miss_p95_ms,"
    "all_p50_ms,all_p95_ms,stages_p50,evidence\n"
    "2026-11-10T09:00:00Z,2026-11-10,demo,Before | early stop,#221,62,50,951,1687,1294,1636,970,1687,,log\n"
    "2026-11-11T06:00:00Z,2026-11-11,phone,After,#236,12,12,250,378,,,250,378,"
    '"decode:4,fingerprint:81,words:75,verify:6",log\n'
)


@pytest.mark.parametrize(
    ("job", "step", "tool"),
    [
        ("2 · Lint & format", "Lint", ("Lint", "Ruff lint")),
        ("4 · Mobile app", "Lint", ("Lint", "Mobile lint")),
        ("3 · Security", "Dependency audit", ("Security", "pip-audit")),
        ("4 · Mobile app", "Dependency audit", ("Security", "npm audit")),
        ("3 · Security", "Scan pull request commits for secrets", ("Security", "Gitleaks")),
        ("4 · Container image", "Scan the image (Trivy)", ("Security", "Trivy")),
        ("4 · Tests", "Test api", ("Tests", "API tests")),
        ("4 · Tests", "Set up job", None),
    ],
)
def test_each_ci_step_is_named_after_its_tool(job, step, tool):
    assert kpi.tool_for(job, step) == tool


def test_only_steps_that_passed_or_failed_are_timed():
    steps = kpi.shape_steps(_jobs())
    assert [(s["tool"], s["ok"], s["seconds"]) for s in steps] == [
        ("Ruff format", True, 4.0),
        ("Ruff lint", True, 6.0),
        ("AI tests", False, 100.0),
        ("Ruff format", True, 2.0),
        ("AI tests", True, 60.0),
        ("Mobile lint", True, 20.0),
    ]


def test_tool_figures_give_runs_failures_times_and_the_latest_result():
    stats = {r["tool"]: r for r in kpi.tool_stats(kpi.shape_steps(_jobs()))}
    assert [r["group"] for r in kpi.tool_stats(kpi.shape_steps(_jobs()))] == ["Lint", "Lint", "Lint", "Tests"]
    ai = stats["AI tests"]
    assert (ai["runs"], ai["fail_rate"], ai["median_s"], ai["p95_s"], ai["max_s"], ai["latest_ok"]) == (
        2, 0.5, 80.0, 100.0, 100.0, True,
    )  # fmt: skip
    assert stats["Ruff format"]["fail_rate"] == 0.0


def test_a_run_that_passed_only_on_a_re_run_is_flaky():
    raw = _raw()
    raw["runs"][1] |= {"run_attempt": 2}
    raw["runs"][0] |= {"run_attempt": 2}  # failed again on the re-run: not flaky, just failing
    data = kpi.shape(raw)
    assert [r["flaky"] for r in data.runs] == [False, True]
    assert kpi.headline(data, [], 0)["flaky_rate"] == 0.5


def test_headline_speed_tests_and_failure_rate():
    import csv
    import io

    speed = list(csv.DictReader(io.StringIO(SPEED_CSV)))
    values = kpi.headline(kpi.shape(_raw() | {"jobs": _jobs()}), [], 0, speed)
    assert values["scan_p50_ms"] == 250.0  # the newest run
    assert values["test_time"] == 80.0  # the AI tests' median; the only suite here
    assert values["ci_failure_rate"] == 0.5
    assert kpi.fmt("scan_p50_ms", 250.0) == "250 ms" and kpi.fmt("test_time", 150.0) == "2.5 min"
    assert (kpi.fmt("test_time", 0.4), kpi.fmt("test_time", 38.0)) == ("< 1 s", "38 s")
    assert kpi.status("scan_p50_ms", 250.0, {"scan_p50_ms": 100}) == "🔴"
    assert kpi.status("ci_failure_rate", 0.05, {"ci_failure_rate": 0.1}) == "🟢"
    empty = kpi.headline(kpi.shape({"pulls": [], "runs": [], "issues": [], "milestones": [], "releases": []}), [], 0)
    assert (empty["scan_p50_ms"], empty["test_time"], empty["ci_failure_rate"], empty["flaky_rate"]) == (
        None, None, None, None,
    )  # fmt: skip


def test_jobs_are_fetched_only_for_recent_finished_runs(monkeypatch):
    runs = [{"id": i, "status": "completed"} for i in range(kpi.MAX_JOB_RUNS + 5)] + [{"id": 999, "status": "queued"}]
    asked = []

    def paged(path, token, key=None):
        asked.append(path)
        return runs if key == "workflow_runs" else []

    monkeypatch.setattr(kpi, "_paged", paged)
    raw = kpi.fetch("owner/repo", "token")
    job_calls = [p for p in asked if p.endswith("/jobs?per_page=100")]
    assert len(job_calls) == kpi.MAX_JOB_RUNS == len(raw["jobs"])
    assert "/repos/owner/repo/actions/runs/999/jobs?per_page=100" not in job_calls


def test_the_report_charts_scan_speed_and_ci_tools(tmp_path):
    root = _repo(tmp_path)
    (root / "docs" / "kpi" / "speed.csv").write_text(SPEED_CSV)
    files = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw() | {"jobs": _jobs()}, root, NOW)
    report, readme = files[root / "docs" / "kpi" / "README.md"], files[root / "README.md"]
    names = {p.name for p in files if isinstance(p, Path)}
    assert {"speed.svg", "suites.svg", "lint.svg", "security.svg", "reliability.svg"} <= names
    assert "## Scan speed" in report and "Before \\| early stop" in report
    assert "| 951 ms 🔴 | 1,687 ms | 1,294 ms | 1,636 ms |" in report
    assert "fingerprint 81 ms, words 75 ms, verify 6 ms" in report
    assert "**951 ms → 250 ms** (-74%)" in report
    assert "## CI tools and tests" in report
    assert "| Tests | AI tests | 2 | 50% | 80 s | 100 s | 100 s | ✅ |" in report
    assert "Scan time, p50 (recognised)" in readme and "**250 ms** 🔴" in readme
    assert "docs/kpi/speed.svg" in readme and "docs/kpi/suites.svg" in readme
    assert "Scan time on the server" in files[root / "docs" / "kpi" / "speed.svg"]
    assert "Scan time since the start" in files[root / "docs" / "kpi" / "speed-history.svg"]
    assert "docs/kpi/speed-history.svg" in readme and "![Scan time since the start](speed-history.svg)" in report


def test_without_speed_rows_or_step_timings_the_sections_say_so(tmp_path):
    root = _repo(tmp_path)
    files = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)
    report, readme = files[root / "docs" / "kpi" / "README.md"], files[root / "README.md"]
    assert "## Scan speed" not in report
    assert "No step timings yet." in report
    assert not {"speed.svg", "suites.svg", "lint.svg", "security.svg"} & {p.name for p in files if isinstance(p, Path)}
    assert "speed.svg" not in readme and "suites.svg" not in readme
    # recognition.csv has timings, but with no scan-speed section the history is left out everywhere
    assert "speed-history.svg" not in {p.name for p in files if isinstance(p, Path)}
    assert "speed-history" not in readme and "speed-history" not in report


def test_every_line_of_a_chart_gets_its_own_colour():
    """Charts draw at most six lines; each group of CI tools stays within that."""
    tools = [*kpi.TOOLS.values(), *kpi.MOBILE_TOOLS.values()]
    assert all(sum(1 for group, _ in tools if group == g) <= 6 for g in ("Lint", "Security", "Tests"))


def test_a_long_legend_goes_on_below_and_a_short_one_changes_nothing():
    suites = [label for group, label in kpi.TOOLS.values() if group == "Tests"]
    suites += [label for group, label in kpi.MOBILE_TOOLS.values() if group == "Tests"]
    assert len(suites) == 6
    svg = kpi.svg_line({name: [("1 Dec", 1.0)] for name in suites}, "t")
    names = re.findall(r'<text x="(\d+)" y="(\d+)" fill="#333">([^<]+)<', svg)
    assert [html.unescape(name) for _, _, name in names] == suites
    assert 'viewBox="0 0 640 276"' in svg
    assert {int(y) for _, y, _ in names} == {255, 271}
    assert all(int(x) + 7 * len(name) <= 640 for x, _, name in names)
    short = kpi.svg_line({"a": [("1 Dec", 1.0)]}, "t")
    assert 'viewBox="0 0 640 260"' in short and '<text x="62" y="255" fill="#333">a</text>' in short


def test_the_last_axis_label_is_not_cut_off():
    svg = kpi.svg_line({"a": [("first", 1.0), ("last", 2.0)]}, "t")
    assert 'text-anchor="end" fill="#555">last</text>' in svg
    assert 'text-anchor="middle" fill="#555">first</text>' in svg


def test_an_eval_row_never_feeds_the_tile_or_the_before_after_line():
    import csv
    import io

    rows = list(csv.DictReader(io.StringIO(SPEED_CSV)))
    newest_eval = rows[1] | {"at": "2026-11-12T06:00:00Z", "source": "eval", "match_p50_ms": "40", "matched": "300"}
    speed = [*rows, newest_eval]
    assert kpi.latest_speed(speed) == 250.0
    assert kpi.before_after(speed).startswith("Live phone scans, recognised p50: **951 ms → 250 ms** (-74%)")
    chart = kpi.speed_chart(speed, 100)
    assert "Eval, recognised p50" in chart and "Phone, recognised p50" in chart


def test_no_before_after_line_from_too_few_scans():
    import csv
    import io

    rows = list(csv.DictReader(io.StringIO(SPEED_CSV)))
    assert kpi.before_after([rows[0], rows[1] | {"matched": str(kpi.MIN_COMPARE_SCANS - 1)}]) is None
    assert kpi.before_after(rows[:1]) is None


def test_the_tools_section_counts_the_runs_it_really_timed(tmp_path):
    root = _repo(tmp_path)
    files = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw() | {"jobs": _jobs()}, root, NOW)
    assert "From the last 2 CI runs' step timings" in files[root / "docs" / "kpi" / "README.md"]


def test_a_run_whose_jobs_cannot_be_read_is_skipped_not_fatal(monkeypatch, capsys):
    import urllib.error

    runs = [{"id": 1, "status": "completed"}, {"id": 2, "status": "completed"}]

    def paged(path, token, key=None):
        if key == "workflow_runs":
            return runs
        if "/runs/1/jobs" in path:
            raise urllib.error.HTTPError(path, 502, "Bad Gateway", {}, None)
        if "/runs/2/jobs" in path:
            return [{"name": "4 · Tests", "steps": []}]
        return []

    monkeypatch.setattr(kpi, "_paged", paged)
    raw = kpi.fetch("owner/repo", "token")
    assert list(raw["jobs"]) == [2]
    assert kpi.shape(raw).timed_runs == 1
    assert "jobs of CI run 1 skipped: HTTPError" in capsys.readouterr().err


def test_a_bad_speed_row_cannot_break_the_report():
    import csv
    import io

    rows = list(csv.DictReader(io.StringIO(SPEED_CSV)))
    broken = rows[1] | {"stages_p50": "light:,words:12.5,verify:6,|x", "what_changed": "a | b"}
    section = "\n".join(kpi.speed_section([rows[0], broken], {}))
    assert "verify 6 ms" in section and "light" not in section and "a \\| b" in section
    assert kpi.before_after([rows[0] | {"match_p50_ms": "0"}, rows[1]]) is None


@pytest.mark.parametrize("error", [json.JSONDecodeError("cut short", "{", 1), KeyError("jobs")])
def test_a_run_with_an_unreadable_jobs_reply_is_skipped(monkeypatch, capsys, error):
    def paged(path, token, key=None):
        if key == "workflow_runs":
            return [{"id": 1, "status": "completed"}]
        if "/jobs" in path:
            raise error
        return []

    monkeypatch.setattr(kpi, "_paged", paged)
    assert kpi.fetch("owner/repo", "token")["jobs"] == {}
    assert f"jobs of CI run 1 skipped: {type(error).__name__}" in capsys.readouterr().err


def test_speed_rows_with_no_source_or_unreadable_numbers_are_left_out():
    import csv
    import io

    rows = list(csv.DictReader(io.StringIO(SPEED_CSV)))
    no_source = {k: v for k, v in rows[1].items() if k != "source"}
    unreadable = rows[1] | {"match_p50_ms": "n/a", "matched": "many"}
    all_bad = rows[1] | {column: "n/a" for column in rows[1] if column.endswith("_ms")}
    points = kpi.speed_chart([rows[0], no_source, all_bad], 100).count("<circle")
    assert points == kpi.speed_chart([rows[0], no_source], 100).count("<circle")  # the bad row draws nothing
    assert kpi.live_rows([no_source, unreadable]) == []
    assert kpi.before_after([unreadable, rows[1]]) is None
    assert kpi._num("12.0") == 12.0 and kpi._num("n/a") is None and kpi._num("") is None


def test_the_summed_test_time_has_a_target():
    targets = kpi.load_settings(REAL_SETTINGS)["targets"]
    assert targets["test_time_s"] == 600
    assert kpi.status("test_time", 300.0, targets) == "🟢"
    assert kpi.status("test_time", 900.0, targets) == "🔴"


def _history(rows: list[tuple[str, str, str, str]]) -> list[dict]:
    return [{"at": d + "T00:00:00Z", "date": d, "stage": st, "p50_ms": a, "p95_ms": b} for d, st, a, b in rows]


def _points(chart: str, series: str) -> list[tuple[float, float]]:
    import re

    found = re.findall(rf'<circle class="{series}" cx="([\d.]+)" cy="([\d.]+)"', chart)
    return [(float(x), float(y)) for x, y in found]


def test_speed_history_keeps_every_run_in_order_and_breaks_the_line_at_gaps():
    recognition = _history(
        [
            ("2026-12-08", "ArtLens-1 shortlist", "250", "511.8"),  # out of order, as a hand edit could leave it
            ("2026-11-10", "Skeleton baseline", "", "156.1"),
            ("2026-11-11", "Skeleton at full catalog", "300", ""),
            ("2026-11-16", "Small reference for poor cameras", "1416.9", "3496.2"),
        ]
    )
    chart = kpi.speed_history_chart(recognition)
    assert chart is not None
    p50, p95 = _points(chart, "p50"), _points(chart, "p95")
    assert [x for x, _ in p95] == sorted(x for x, _ in p95) and p95[0][0] == 60.0  # run 1 on the left edge
    assert len(p50) == 3 and p50[0][0] > 60.0  # p50 starts at run 2
    assert chart.count('<path class="p95"') == 2  # the missing p95 at run 3 breaks the line
    days = [chart.index(d) for d in ("10 Nov", "11 Nov", "16 Nov", "8 Dec")]
    assert days == sorted(days)


def test_speed_history_names_the_start_the_slowest_run_now_and_the_big_changes():
    recognition = _history(
        [
            ("2026-11-10", "Skeleton baseline", "", "150"),
            ("2026-11-12", "Cluttered views added (baseline)", "200", "600"),
            ("2026-11-13", "Small change", "210", "620"),
            ("2026-11-16", "Small reference for poor cameras", "1400", "3500"),
            ("2026-12-08", "ArtLens-1 shortlist (seed 41)", "250", "830"),
        ]
    )
    chart = kpi.speed_history_chart(recognition, target=1500)
    assert "start: 0.15 s" in chart and "slowest: 3.50 s" in chart and "now: 0.83 s" in chart
    assert "p95 3.50 s → 0.83 s (-76%) since the slowest run" in chart
    assert "p95 target 1.50 s" in chart and 'stroke-dasharray="6 4"' in chart
    assert "Getting slower" in chart and "Faster again" in chart
    notes = re.findall(r'<text class="note"[^>]*>([^<]*)</text>', chart)
    assert notes == ["Cluttered views added"]  # +300%; the 3% step gets no note, peak and now have labels
    assert "0 s" in chart and "1 s" in chart  # the axis is in seconds


def test_speed_history_escapes_evaluation_names():
    recognition = _history(
        [("2026-11-10", "Base", "", "100"), ("2026-11-11", '<script>alert("x")</script> & more', "", "900")]
    )
    chart = kpi.speed_history_chart(recognition)
    assert "<script>" not in chart and "&lt;script&gt;" in chart


def test_speed_history_without_a_slower_then_faster_story_has_no_headline():
    chart = kpi.speed_history_chart(_history([("2026-11-10", "A", "", "100"), ("2026-11-11", "B", "", "200")]))
    assert "since the slowest run" not in chart and "Faster again" not in chart


def test_no_speed_history_without_timings():
    assert kpi.speed_history_chart([]) is None
    assert kpi.speed_history_chart([{"date": "2026-11-10", "p50_ms": "", "p95_ms": ""}]) is None


# ---------- website dashboard data (#300) ----------


def test_the_saved_release_list_is_rebuilt_with_every_report(tmp_path):
    root = _repo(tmp_path)
    saved = root / "website" / "data" / "updates.json"
    built = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)
    assert json.loads(built[saved]) == [
        {"version": "1.1.0", "date": "2026-11-12", "changes": [{"kind": "new", "text": "app: scan “faster” (#7)"}]}
    ]
    # A changelog it can't read never replaces the list with an empty one.
    (root / "CHANGELOG.md").write_text("# Changelog\n")
    assert saved not in kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)


def test_the_script_needs_no_installed_packages():
    """The workflow runs it with the runner's own Python."""
    script = Path(kpi.__file__)
    result = subprocess.run([sys.executable, "-S", str(script), "--help"], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_the_dashboard_json_is_written_with_the_report(tmp_path):
    root = _repo(tmp_path)
    files = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)
    data = json.loads(files[root / "website" / "data" / "kpi.json"])
    assert set(data) == {"generated", "speed", "recognition", "tests", "releases", "models", "quality"}
    assert data["generated"] == NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", data["generated"])
    assert data["recognition"][-1] == {
        "date": "2026-11-12", "at": "2026-11-12T07:00:00Z", "stage": "", "indexed_artworks": 10000.0,
        "queries": 400.0, "false_matches": 0.0,
        "recall_overall": 0.73, "recall_full": 0.99, "recall_angled": 0.95, "recall_screen": 0.88,
        "recall_partial": 0.68, "recall_zoomed": 0.16, "recall_cluttered": None, "recall_oldcam": None,
        "p50_ms": 30.0, "p95_ms": 78.0,
    }  # fmt: skip
    # "Better | words": a "|" is not plain text, so that label is blanked.
    assert data["releases"] == [{"tag": "v1.0.0", "date": "2026-11-11"}]
    assert data["speed"] == []  # the small repository has no speed.csv
    assert data["tests"] == [{"date": "2026-11-12", "test_functions": 3.0}]


def test_the_dashboard_json_keeps_only_allowed_columns_and_blanks_as_null():
    speed = [
        {"date": "2026-12-01", "scans": "10", "all_p50_ms": "250", "all_p95_ms": "", "what_changed": " faster ",
         "evidence": "activity log api.log", "source": "phone", "install_id": "abc123", "ip": "10.0.0.1"},
        {"date": "", "scans": "5", "all_p50_ms": "1"},
    ]  # fmt: skip
    data = json.loads(kpi.dashboard_json(kpi.shape(_raw()), [], speed, [], NOW))
    assert data["speed"] == [
        {
            "date": "2026-12-01",
            "scans": 10.0,
            "all_p50_ms": 250.0,
            "all_p95_ms": None,
            "at": "",
            "source": "phone",
            "what_changed": "faster",
        }
    ]
    assert "api.log" not in json.dumps(data) and "10.0.0.1" not in json.dumps(data)


def _result(group: str, ok: bool, tool: str = "Gitleaks") -> dict:
    return {"group": group, "tool": tool, "ok": ok}


def test_the_dashboard_counts_passed_runs_suites_and_scans_and_never_says_which_failed():
    steps = [_result("Tests", True), _result("Tests", False), _result("Security", True), _result("Lint", False)]
    steps.append(_result("Tests", False, "Coverage merge"))  # not a test suite, so not counted
    # The website's browser tests have their own count, and are in no other.
    steps += [_result("Tests", True, kpi.PLAYWRIGHT), _result("Tests", True, kpi.PLAYWRIGHT)]
    steps.append(_result("Tests", False, kpi.PLAYWRIGHT))
    data = kpi.Data([], [{"ok": True}, {"ok": True}, {"ok": False}], [], [], [], steps)
    text = kpi.dashboard_json(data, [], [], [], NOW)
    assert json.loads(text)["quality"] == {
        "runs": {"passed": 2, "total": 3},
        "tests": {"passed": 1, "total": 2},
        "playwright": {"passed": 2, "total": 3},
        "security": {"passed": 1, "total": 1},
    }
    assert "Gitleaks" not in text


def test_the_dashboard_counts_only_the_newest_runs(monkeypatch):
    monkeypatch.setattr(kpi, "MAX_JOB_RUNS", 2)
    runs = [{"ok": False}, {"ok": True}, {"ok": True}]  # oldest first, as shape() leaves them
    assert kpi.quality_counts(kpi.Data([], runs, [], [], []))["runs"] == {"passed": 2, "total": 2}


def test_dashboard_releases_are_in_date_order_with_versions_breaking_same_day_ties():
    raw = _raw() | {
        "releases": [
            {"tag_name": "v1.43.0", "published_at": "2026-12-10T11:00:00Z"},
            {"tag_name": "v1.9.0", "published_at": "2026-12-10T05:00:00Z"},
            {"tag_name": "v1.10.0", "published_at": "2026-12-10T04:00:00Z"},
            {"tag_name": "<img src=x>", "published_at": "2026-12-10T04:00:00Z"},
            {"tag_name": "v2.0.0", "published_at": None},
        ]
    }
    data = json.loads(kpi.dashboard_json(kpi.shape(raw), [], [], [], NOW))
    assert [r["tag"] for r in data["releases"]] == ["v1.9.0", "v1.10.0", "v1.43.0"]


@pytest.mark.parametrize("cell", ["nan", "NaN", "inf", "-inf", "abc", "1,5", "n/a"])
@pytest.mark.parametrize(
    ("table", "column"), [("recognition", "recall_overall"), ("speed", "all_p50_ms"), ("tests", "test_functions")]
)
def test_a_cell_that_is_not_a_finite_number_becomes_null_so_the_json_stays_valid(cell, table, column):
    rows = [{"date": "2026-12-01", column: cell}]
    tables = {"recognition": [], "speed": [], "tests": []} | {table: rows}
    text = kpi.dashboard_json(kpi.shape(_raw()), tables["recognition"], tables["speed"], tables["tests"], NOW)
    assert json.loads(text)[table][0][column] is None
    assert "NaN" not in text and "Infinity" not in text


@pytest.mark.parametrize(
    "label",
    [
        "/Users/someone/artlens/api.log",
        "see https://example.com/x",
        "C:\\logs\\scan.txt",
        "~/secrets/key",
        "owner@example.com",
        "error <script>alert(1)</script>",
        "bad\x00control",
    ],
)
def test_labels_that_look_like_paths_urls_emails_or_markup_are_blanked(label):
    rows = [{"date": "2026-12-01", "all_p50_ms": "250", "source": "phone", "what_changed": label}]
    data = json.loads(kpi.dashboard_json(kpi.shape(_raw()), [], rows, [], NOW))
    assert data["speed"][0]["what_changed"] == ""


def test_plain_labels_are_kept_and_long_ones_are_cut():
    plain = "ArtLens-1 shortlist (seed 41): words top 10 + crops, light gate 150 (#238); 30 → 40"
    long = "word " * 60
    rows = [{"date": "2026-12-01", "stage": plain}, {"date": "2026-12-02", "stage": long}]
    data = json.loads(kpi.dashboard_json(kpi.shape(_raw()), rows, [], [], NOW))
    assert data["recognition"][0]["stage"] == plain
    assert len(data["recognition"][1]["stage"]) == kpi.LABEL_LIMIT and data["recognition"][1]["stage"].endswith("…")


def test_every_label_in_the_real_kpi_files_is_still_published():
    for name, column in (("speed.csv", "what_changed"), ("recognition.csv", "stage")):
        for row in kpi.read_csv(REAL_SETTINGS.parent / name):
            if row.get(column):
                assert kpi._label(row[column]), row[column]


def test_the_recognition_table_shows_precision_and_rejection(tmp_path):
    root = _repo(tmp_path)
    csv_path = root / "docs" / "kpi" / "recognition.csv"
    lines = csv_path.read_text().splitlines()
    lines[0] += ",answered,precision,rejection_rate"
    lines[1] += ",,,"  # an older row, measured before these figures existed
    lines[2] += ",412,0.995,0.12"
    csv_path.write_text("\n".join(lines) + "\n")
    report = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)[root / "docs" / "kpi" / "README.md"]
    assert "| Wrong | Precision (answers) | No answer | p95 |" in report
    assert "| 2 | — | — | 150 ms |" in report
    assert "| 0 | 99.5% (412) 🟢 | 12.0% | 78 ms |" in report
    lines[2] = lines[2].replace(",412,0.995,", ",,0.98,")  # below target, and no answer count
    csv_path.write_text("\n".join(lines) + "\n")
    report = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)[root / "docs" / "kpi" / "README.md"]
    assert "| 0 | 98.0% 🔴 | 12.0% | 78 ms |" in report


def test_the_hard_photos_have_their_own_table(tmp_path):
    root = _repo(tmp_path)
    readme = root / "docs" / "kpi" / "README.md"
    assert "### Hard photos" not in kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)[readme]
    (root / "docs" / "kpi" / "hard-cases.csv").write_text(
        "date,stage,queries,recall_overall,recall_glare,recall_dim,recall_blur,recall_steep,recall_cutoff,"
        "answered,precision,false_matches,unknown_queries,false_matches_unknown,p95_ms\n"
        "2026-12-30,Before,1200,0.7,0.9,0.7,0.75,0.4,0.85,700,1.0,0,200,0,1500.4\n"
        "2026-12-30,Bad|run,10,0.5,,,,,,4,0.75,1,,,9\n"
        "2026-12-30,Partial,10,0.5,,,,,,,1.0,,200,,\n"
        "2026-12-30,Cut\n"
    )
    report = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)[readme]
    assert "| Glare | Dim light | Blur | Steep angle | Cut off |" in report
    assert "| Before | 1,200 | 70% | 90% | 70% | 75% | 40% | 85% | 100.0% (700) 🟢 | 0 | 0 of 200 | 1500 ms |" in report
    assert "| 10 | 50% | — | — | — | — | — | 75.0% (4) 🔴 | 1 | — | 9 ms |" in report
    assert "| Partial | 10 | 50% | — | — | — | — | — | 100.0% 🟢 | — | — | — |" in report
    assert "| Cut | — | — | — | — | — | — | — | — | — | — | — |" in report


def test_the_hard_table_covers_every_hard_photo_type():
    text = (REAL_SETTINGS.parents[2] / "ai" / "artlens_ai" / "views.py").read_text()
    listed = text.split("HARD_VIEW_TYPES = (")[1].split(")")[0]
    assert [name.strip().strip('"') for name in listed.split(",")] == list(kpi.HARD_VIEWS)
