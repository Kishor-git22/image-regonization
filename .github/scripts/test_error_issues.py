"""GlitchTip errors become GitHub issues with a fix-by time, and nothing private reaches this public repo."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import error_issues as sync
import pytest
import yaml

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
WORKFLOW = Path(__file__).resolve().parents[1] / "workflows" / "error-issues.yml"


def error(number=7, platform="python", last=NOW, **more):
    return {
        "id": str(number),
        "title": "ValueError: secret visitor text",
        "culprit": "/v1/private/path",
        "metadata": {"type": "ValueError", "value": "secret visitor text", "filename": "secret.py"},
        "project": {"platform": platform, "name": "x"},
        "count": "3",
        "status": "unresolved",
        "firstSeen": (NOW - timedelta(hours=5)).isoformat(),
        "lastSeen": last.isoformat().replace("+00:00", "Z"),
    } | more


class Tips:
    def __init__(self, *errors, others=()):
        self.errors = {e["id"]: e for e in errors}
        self.others = {e["id"]: e for e in others}
        self.marked = {}

    def unresolved(self):
        return list(self.errors.values())

    def issue(self, number):
        return self.errors.get(number) or self.others.get(number)

    def event_times(self, number):
        return [NOW, NOW - timedelta(hours=5)]

    def set_status(self, number, status):
        self.marked[number] = status


class Hub:
    owner = "owner"

    def __init__(self, *issues):
        self.issues = {i["number"]: i for i in issues}
        self.comments = []

    def tracked(self):
        found = {}
        for issue in self.issues.values():
            marker = sync.MARKER.search(issue["body"])
            found[marker[1]] = dict(issue) | {"due": sync.when(marker[2]), "done": bool(marker[3])}
        return found

    def ensure_labels(self):
        pass

    def create(self, title, body, labels):
        number = len(self.issues) + 100
        self.issues[number] = issue_of(number, title=title, body=body, labels=labels)
        return number

    def update(self, number, **fields):
        if "labels" in fields:
            fields["labels"] = [{"name": name} for name in fields["labels"]]
        self.issues[number].update(fields)

    def comment(self, number, text):
        self.comments.append((number, text))


def issue_of(number, labels=(), **more):
    issue = {"number": number, "state": "open", "state_reason": None, "closed_at": None}
    return issue | {"labels": [{"name": name} for name in labels]} | more


def opened(tips, now=NOW):
    hub = Hub()
    sync.Sync(tips, hub, now).run()
    return hub, next(iter(hub.issues.values()))


def closed(tips, hub, at=NOW, reason="completed"):
    next(iter(hub.issues.values())).update(state="closed", state_reason=reason, closed_at=at.isoformat())


@pytest.mark.parametrize(
    ("platform", "part", "area", "hours"),
    [
        ("python", "Server", "area: api", 24),
        ("javascript", "Website", "area: app", 72),
        ("react-native", "Phone app", "area: app", 72),
        (None, "Other", "area: infra", 72),
    ],
)
def test_a_new_error_opens_an_issue_with_its_times_and_a_fix_by_time(platform, part, area, hours):
    _, issue = opened(Tips(error(platform=platform)))
    assert issue["title"] == f"{part} error: ValueError (GlitchTip 7)"
    assert [label["name"] for label in issue["labels"]] == ["glitchtip", "bug", "priority: high", area]
    assert "| First seen | 31 Dec 2026, 07:00 UTC (31 Dec, 12:30 India) |" in issue["body"]
    assert "| Last seen | 31 Dec 2026, 12:00 UTC (31 Dec, 17:30 India) |" in issue["body"]
    assert "| Events | 3 |" in issue["body"]
    assert f"**{sync.shown(NOW + timedelta(hours=hours))}**" in issue["body"]
    assert issue["body"].count("\n- 31 Dec 2026") == 2  # each event's time
    assert "https://app.glitchtip.com/art-lens/issues/7" in issue["body"]


def test_the_message_page_and_file_never_reach_the_public_issue():
    _, issue = opened(Tips(error()))
    assert "secret" not in json.dumps(issue) and "private" not in json.dumps(issue)


@pytest.mark.parametrize("name", ["bob@example.com", "Error: hi", "a" * 61, "x](http://evil)", "", None, "@someone"])
def test_a_type_that_is_not_a_plain_name_is_not_shown(name):
    _, issue = opened(Tips(error(metadata={"type": name})))
    assert issue["title"] == "Server error: Error (GlitchTip 7)"


def test_a_second_run_changes_nothing():
    tips = Tips(error())
    hub, issue = opened(tips)
    before = json.dumps(issue)
    done = sync.Sync(tips, hub, NOW + timedelta(hours=1)).run()
    assert not any(done.values()) and json.dumps(issue) == before and len(hub.issues) == 1


def test_windows_line_ends_after_an_edit_on_github_do_not_count_as_a_change():
    tips = Tips(error())
    hub, issue = opened(tips)
    issue["body"] = issue["body"].replace("\n", "\r\n")
    assert sync.Sync(tips, hub, NOW).run()["updated"] == 0


def test_another_event_updates_the_issue_and_keeps_the_fix_by_time():
    hub, issue = opened(Tips(error()))
    due = sync.MARKER.search(issue["body"])[2]
    done = sync.Sync(Tips(error(count="4", last=NOW + timedelta(hours=2))), hub, NOW + timedelta(hours=3)).run()
    assert done["updated"] == 1 and "| Events | 4 |" in issue["body"]
    assert sync.MARKER.search(issue["body"])[2] == due


def test_an_issue_past_its_time_is_marked_overdue_once():
    tips = Tips(error())
    hub, issue = opened(tips)
    assert sync.Sync(tips, hub, NOW + timedelta(hours=23)).run()["overdue"] == 0
    assert sync.Sync(tips, hub, NOW + timedelta(hours=25)).run()["overdue"] == 1
    assert "overdue" in [label["name"] for label in issue["labels"]]
    assert "bug" in [label["name"] for label in issue["labels"]]
    assert sync.Sync(tips, hub, NOW + timedelta(hours=26)).run()["overdue"] == 0
    assert len(hub.comments) == 1 and hub.comments[0][1].startswith("@owner ")


def test_an_open_issue_is_still_chased_after_glitchtip_forgot_the_error():
    hub, issue = opened(Tips(error()))
    done = sync.Sync(Tips(), hub, NOW + timedelta(days=31)).run()
    assert done["overdue"] == 1 and issue["state"] == "open"


def test_closing_the_issue_resolves_the_error():
    tips = Tips(error())
    hub, _ = opened(tips)
    closed(tips, hub, at=NOW - timedelta(minutes=30))  # an old page failed once more, within the hour
    assert sync.Sync(tips, hub, NOW).run()["resolved"] == 1
    assert tips.marked == {"7": "resolved"}


def test_not_planned_ignores_the_error_even_when_it_comes_back():
    tips = Tips(error())
    hub, issue = opened(tips)
    closed(tips, hub, at=NOW - timedelta(days=2), reason="not_planned")
    sync.Sync(tips, hub, NOW).run()
    assert tips.marked == {"7": "ignored"} and issue["state"] == "closed"


def test_an_error_that_comes_back_opens_the_issue_again_with_a_new_time():
    tips = Tips(error())
    hub, issue = opened(tips)
    sync.Sync(tips, hub, NOW + timedelta(hours=25)).run()  # overdue
    closed(tips, hub, at=NOW + timedelta(hours=26))
    later = NOW + timedelta(hours=30)
    done = sync.Sync(Tips(error(last=later)), hub, later).run()
    assert done["reopened"] == 1 and done["overdue"] == 0 and issue["state"] == "open"
    assert "overdue" not in [label["name"] for label in issue["labels"]]
    assert sync.when(sync.MARKER.search(issue["body"])[2]) == later + timedelta(hours=24)


@pytest.mark.parametrize(("status", "reason"), [("resolved", "completed"), ("ignored", "not_planned")])
def test_resolving_in_glitchtip_closes_the_issue(status, reason):
    hub, issue = opened(Tips(error()))
    done = sync.Sync(Tips(others=[error(status=status)]), hub, NOW + timedelta(days=9)).run()
    assert done["closed"] == 1 and done["overdue"] == 0
    assert (issue["state"], issue["state_reason"]) == ("closed", reason)


@pytest.mark.parametrize(
    "title",
    ["RuntimeError: ArtLens API test error (#386): error tracking works", "Error: ArtLens website test"],
)
def test_a_test_error_is_resolved_without_an_issue(title):
    tips, hub = Tips(error(title=title)), Hub()
    sync.Sync(tips, hub, NOW).run()
    assert tips.marked == {"7": "resolved"} and not hub.issues


def test_made_up_errors_cannot_flood_the_issue_list():
    tips = Tips(*(error(n, firstSeen=(NOW - timedelta(minutes=n)).isoformat()) for n in range(1, 31)))
    hub = Hub()
    done = sync.Sync(tips, hub, NOW).run()
    assert (done["opened"], done["waiting"]) == (5, 25)
    assert "GlitchTip 30)" in next(iter(hub.issues.values()))["title"]  # the oldest first
    for _ in range(5):
        done = sync.Sync(tips, hub, NOW).run()
    assert len(hub.issues) == 20 and done["waiting"] == 10


def github(monkeypatch, pages, code=0):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs.get("input")))
        return subprocess.CompletedProcess(command, code, json.dumps(pages), "no access")

    monkeypatch.setattr(sync.subprocess, "run", run)
    return calls


def test_only_the_bots_own_issues_are_tracked(monkeypatch):
    marker = "<!-- glitchtip:{} due:2027-01-01T00:00:00+00:00 -->"
    mine = issue_of(1, body=marker.format(7), user={"login": sync.BOT})
    fake = issue_of(2, body=marker.format(8), user={"login": "stranger"})
    pull = issue_of(3, body=marker.format(9), user={"login": sync.BOT}, pull_request={})
    plain = issue_of(4, body=None, user={"login": sync.BOT})
    github(monkeypatch, [[mine, fake], [pull, plain]])
    assert list(sync.GitHub("owner/repo").tracked()) == ["7"]


def test_only_missing_labels_are_made(monkeypatch):
    calls = github(monkeypatch, [[{"name": "glitchtip"}]])
    sync.GitHub("owner/repo").ensure_labels()
    assert [json.loads(body)["name"] for _, body in calls if body] == ["overdue"]


def test_a_new_issue_is_assigned_to_the_owner(monkeypatch):
    calls = github(monkeypatch, {"number": 5})
    assert sync.GitHub("owner/repo").create("t", "b", ["bug"]) == 5
    assert json.loads(calls[0][1])["assignees"] == ["owner"]


def test_a_github_error_stops_the_run(monkeypatch):
    github(monkeypatch, [], code=1)
    with pytest.raises(sync.SyncError, match="no access"):
        sync.GitHub("owner/repo").tracked()


class Reply:
    def __init__(self, body, link=""):
        self.body, self.headers = body, {"Link": link}

    def read(self, *_):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


def glitchtip(monkeypatch, answer):
    tips, asked = sync.GlitchTip("t0ken"), []

    def open_(request, timeout):
        asked.append(request)
        if isinstance(answer, Exception):
            raise answer
        return Reply(json.dumps(answer).encode())

    monkeypatch.setattr(tips._opener, "open", open_)
    return tips, asked


def http_error(code):
    return sync.urllib.error.HTTPError("https://x/?t0ken", code, "no", {}, None)


def test_glitchtip_is_asked_for_unresolved_errors_with_the_token_in_a_header(monkeypatch):
    tips, asked = glitchtip(monkeypatch, [error()])
    assert len(tips.unresolved()) == 1
    assert asked[0].full_url.startswith(
        "https://app.glitchtip.com/api/0/organizations/art-lens/issues/?query=is%3Aunre"
    )
    assert asked[0].get_header("Authorization") == "Bearer t0ken" and "t0ken" not in asked[0].full_url


def test_marking_resolved_sends_the_status(monkeypatch):
    tips, asked = glitchtip(monkeypatch, {})
    tips.set_status("7", "resolved")
    assert (asked[0].method, json.loads(asked[0].data)) == ("PUT", {"status": "resolved"})
    assert asked[0].full_url.endswith("/issues/7/")


@pytest.mark.parametrize("name", ["date_created", "dateCreated"])  # what 7.0.3 answers, and its usual spelling
def test_event_times_are_newest_first(monkeypatch, name):
    tips, _ = glitchtip(monkeypatch, [{name: "2026-12-31T01:00:00Z"}, {name: "2026-12-31T02:00:00Z"}])
    assert [moment.hour for moment in tips.event_times("7")] == [2, 1]


@pytest.mark.parametrize("failure", [http_error(401), http_error(500), sync.urllib.error.URLError("x"), TimeoutError()])
def test_a_glitchtip_failure_is_reported_without_the_token(monkeypatch, failure):
    tips, _ = glitchtip(monkeypatch, failure)
    with pytest.raises(sync.SyncError) as raised:
        tips.unresolved()
    assert "t0ken" not in str(raised.value)


def test_an_unknown_error_is_none_but_an_unknown_organization_stops_the_run(monkeypatch):
    tips, _ = glitchtip(monkeypatch, http_error(404))
    assert tips.issue("7") is None
    with pytest.raises(sync.SyncError, match="art-lens"):
        tips.unresolved()


def test_no_redirect_is_followed():
    assert sync._NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere") is None


def test_without_a_token_the_run_only_warns(monkeypatch, capsys):
    monkeypatch.delenv("GLITCHTIP_TOKEN", raising=False)
    assert sync.main() == 0
    assert "::warning::GLITCHTIP_TOKEN is not set" in capsys.readouterr().out


def ran(monkeypatch, **counts):
    result = {"waiting": 0, "server_waiting": 0, "failed": 0} | counts
    monkeypatch.setattr(sync.Sync, "run", lambda _self: result)


def test_the_run_reports_what_it_did_and_fails_on_an_error(monkeypatch, capsys):
    monkeypatch.setenv("GLITCHTIP_TOKEN", "t0ken")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    ran(monkeypatch, opened=5, waiting=2)
    assert sync.main() == 0
    out = capsys.readouterr().out
    assert "opened 5" in out and "::warning::2 errors wait" in out

    def fail(*_):
        raise sync.SyncError("GlitchTip answered 401")

    monkeypatch.setattr(sync.Sync, "run", fail)
    assert sync.main() == 1
    assert "::error::GlitchTip answered 401" in capsys.readouterr().out


def test_the_workflow_runs_hourly_on_main_with_only_what_it_needs():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    assert set(workflow[True]) == {"schedule", "workflow_dispatch"}  # never on a pull request
    assert workflow["permissions"] == {} and workflow["concurrency"]["cancel-in-progress"] is False
    job = workflow["jobs"]["sync"]
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert [step for step in job["steps"] if "GLITCHTIP_TOKEN" in str(step)] == [job["steps"][-1]]


@pytest.mark.parametrize("counts", [{"failed": 1}, {"waiting": 1, "server_waiting": 1}])
def test_the_run_fails_when_an_error_was_skipped_or_a_server_error_waits(monkeypatch, counts):
    monkeypatch.setenv("GLITCHTIP_TOKEN", "t0ken")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    ran(monkeypatch, **counts)
    assert sync.main() == 1


@pytest.mark.parametrize(("reason", "status"), [("completed", "resolved"), ("not_planned", "ignored")])
@pytest.mark.parametrize("days", [0, 5], ids=["time left", "time over"])
def test_an_issue_a_person_opens_again_stays_open(reason, status, days):
    tips = Tips(error())
    hub, issue = opened(tips)
    due = sync.when(sync.MARKER.search(issue["body"])[2])
    closed(tips, hub, reason=reason)
    sync.Sync(tips, hub, NOW).run()
    issue.update(state="open", state_reason="reopened")
    tips, later = Tips(others=[error(status=status)]), NOW + timedelta(days=days, hours=1)
    assert sync.Sync(tips, hub, later).run()["reopened"] == 1
    assert issue["state"] == "open" and tips.marked == {"7": "unresolved"}
    assert sync.when(sync.MARKER.search(issue["body"])[2]) == (later + timedelta(hours=24) if days else due)
    assert not any(sync.Sync(Tips(error()), hub, later).run().values())  # and only once


def test_an_issue_opened_again_after_glitchtip_forgot_the_error_is_chased():
    hub, issue = opened(Tips(error()))
    closed(None, hub)
    sync.Sync(Tips(), hub, NOW).run()
    issue.update(state="open", state_reason="reopened")
    later = NOW + timedelta(days=40)
    assert sync.Sync(Tips(), hub, later).run()["reopened"] == 1
    due = later + timedelta(hours=24)  # still a server error
    assert sync.when(sync.MARKER.search(issue["body"])[2]) == due and issue["state"] == "open"
    assert sync.due_row(due) in issue["body"].splitlines() and issue["body"].count("**Fix by**") == 1


def test_closing_early_keeps_the_fix_by_time_when_the_error_comes_back():
    hub, issue = opened(Tips(error()))
    due = sync.MARKER.search(issue["body"])[2]
    closed(None, hub, at=NOW + timedelta(hours=1))
    later = NOW + timedelta(hours=4)
    assert sync.Sync(Tips(error(last=later)), hub, later).run()["reopened"] == 1
    assert sync.MARKER.search(issue["body"])[2] == due


def test_a_duplicate_is_ignored_not_resolved():
    tips = Tips(error())
    hub, _ = opened(tips)
    closed(tips, hub, at=NOW - timedelta(days=2), reason="duplicate")
    sync.Sync(tips, hub, NOW).run()
    assert tips.marked == {"7": "ignored"}


def test_made_up_website_errors_never_hold_up_a_server_error():
    fakes = [error(n, "javascript", firstSeen=(NOW - timedelta(days=1)).isoformat()) for n in range(100, 140)]
    hub = Hub()
    for _ in range(5):
        sync.Sync(Tips(*fakes), hub, NOW).run()
    done = sync.Sync(Tips(*fakes, error()), hub, NOW).run()
    assert done["opened"] == 1 and done["waiting"] == 20 and done["server_waiting"] == 0
    assert any(issue["title"].startswith("Server error") for issue in hub.issues.values())


def test_a_failing_error_does_not_stop_the_others(capsys):
    class Broken(Tips):
        def event_times(self, number):
            if number == "1":
                raise sync.SyncError("GlitchTip answered 500")
            return super().event_times(number)

    hub = Hub()
    done = sync.Sync(Broken(error(1, count="x"), error(2, count="x"), error(3)), hub, NOW).run()
    assert (done["failed"], done["opened"]) == (2, 1)
    assert "::error::GlitchTip error 1: GlitchTip answered 500" in capsys.readouterr().out
    assert sync.Sync(Tips(error(1), error(2), error(3)), hub, NOW).run()["opened"] == 2


def test_a_failed_overdue_label_repeats_the_notice():
    class NoLabels(Hub):
        broken = True

        def update(self, number, **fields):
            if self.broken and "labels" in fields:
                raise sync.SyncError("rate limit")
            super().update(number, **fields)

    hub, tips = NoLabels(), Tips(error())
    sync.Sync(tips, hub, NOW).run()
    late = NOW + timedelta(hours=25)
    assert sync.Sync(tips, hub, late).run()["failed"] == 1
    hub.broken = False
    assert sync.Sync(tips, hub, late).run()["overdue"] == 1 and len(hub.comments) == 2


def test_a_package_name_or_web_address_is_not_shown_in_full():
    assert sync.error_type(error(metadata={"type": "sqlalchemy.exc.TimeoutError"})) == "TimeoutError"
    assert sync.error_type(error(metadata={"type": "www.example.com"})) == "com"


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("android.app.RemoteServiceException$CrashedByAdbException", "CrashedByAdbException"),
        ("com.example.Camera$1", "Camera"),
        ("com.example.Camera$open$2", "open"),
        ("$1", "Error"),
        ("Camera$Mia Smith", "Error"),
        ("A$" + "b" * 60, "Error"),
    ],
)
def test_a_java_class_inside_another_keeps_its_own_name(name, shown):
    assert sync.error_type(error(metadata={"type": name})) == shown


@pytest.mark.parametrize(("pages", "read"), [(3, 3), (50, 10)])
def test_every_page_of_errors_is_read_up_to_a_limit(monkeypatch, capsys, pages, read):
    tips, asked = sync.GlitchTip("t0ken"), []

    def open_(request, timeout):
        asked.append(request.full_url)
        more = "true" if len(asked) < pages else "false"
        link = f'<https://x>; rel="prev"; results="true"; cursor="old", <https://x>; rel="next"; results="{more}"; '
        return Reply(json.dumps([error(len(asked))]).encode(), f'{link}cursor="c{len(asked)}"')

    monkeypatch.setattr(tips._opener, "open", open_)
    assert len(tips.unresolved()) == read == len(asked)
    assert "cursor" not in asked[0] and "cursor=c1" in asked[1]
    assert ("::warning::" in capsys.readouterr().out) is (pages > read)
