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
