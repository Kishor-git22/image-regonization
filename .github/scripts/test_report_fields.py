"""A test error passes only when it holds nothing but the documented fields, and nothing it holds is printed."""

import copy
import json

import error_issues as sync
import pytest
import report_fields
import yaml
from test_error_issues import WORKFLOW, Reply, http_error

HOSTILE = "::set-output::x](http://evil)\n# <script>bob@example.com 198.51.100.7"


def event(part="app", **more):
    """An event as GlitchTip 7.0.3 returns it (IssueEventDetailSchema and get_entries in its source)."""
    text = report_fields.PARTS[part][1]
    file = "/index.bundle" if part == "app" else "/js/app.js"
    frame = {"filename": file, "absPath": file, "function": "onPress", "lineNo": 12, "colNo": 5, "context": []}
    if part == "app":
        frame["inApp"] = True
    error = {"type": "Error", "value": text, "stacktrace": {"frames": [frame, dict(frame)]}}
    made = {
        "id": "0" * 31 + "7",
        "eventID": "a" * 32,
        "projectID": 5,
        "groupID": "7",
        "dateCreated": "2026-12-31T12:00:00.123000Z",
        "dateReceived": "2026-12-31T12:00:01Z",
        "dist": None,
        "culprit": f"onPress({file})",
        "packages": None,
        "type": "error",
        "title": f"Error: {text}",
        "message": f"Error: {text}",
        "metadata": {"type": "Error", "value": text, "filename": file, "function": "onPress"},
        "tags": [{"key": "environment", "value": "production"}],
        "entries": [{"type": "exception", "data": {"values": [error], "hasSystemFrames": True}}],
        "contexts": None,
        "context": None,
        "user": {"ip_address": "203.0.113.0"},
        "sdk": None,
        "platform": "javascript",
        "errors": None,
        "userReport": None,
        "nextEventID": None,
        "previousEventID": "b" * 32,
    }
    if part == "app":
        error["mechanism"] = {"type": "onerror", "handled": False}
        made["tags"] += [{"key": "os.name", "value": "Android"}, {"key": "device", "value": "SM-A155F"}]
        made["contexts"] = {
            "device": {"type": "device", "model": "SM-A155F"},
            "os": {"type": "os", "name": "Android", "version": "16"},
            "app": {"type": "app", "app_version": "1.4.0"},
        }
        made["sdk"] = {
            "name": "sentry.javascript.react-native",
            "version": "8.28.0",
            "packages": [{"name": "npm:@sentry/react-native", "version": "8.28.0"}],
            "integrations": ["ReactNativeErrorHandlers", "Release"],
        }
    else:
        made["entries"].append({"type": "request", "data": {"url": "/scan", "cookies": None, "headers": None}})
    return made | more


def put(made, path, value):
    """Set the value at a path such as entries.0.data."""
    *parents, last = (int(step) if step.isdigit() else step for step in path.split("."))
    for step in parents:
        made = made[step]
    made[last] = value


@pytest.mark.parametrize("part", ["app", "website"])
def test_a_clean_event_passes(part):
    assert report_fields.problems(event(part), part) == []


@pytest.mark.parametrize("model", ["SM-S918B", "iPhone 15 Pro", "moto g(60)", "moto g⁷ power", "Mia's 手机"])
def test_any_phone_model_is_allowed(model):
    made = event()
    put(made, "contexts.device.model", model)
    put(made, "tags.2.value", model)
    assert report_fields.problems(made, "app") == []


def test_a_build_id_instead_of_the_systems_name_fails():
    made = event()
    put(made, "contexts.os.name", "POCO/vayu_eea/vayu:11/RKQ1.200826.002/V12.5.4.0.RJUEUXM:user/release-keys")
    assert report_fields.problems(made, "app") == ["contexts.os.name: not in the expected form"]


@pytest.mark.parametrize("platform", ["java", "native"])
def test_an_android_crash_with_module_names_has_allowed_fields(platform):
    """The frames of #404: class names for Kotlin and Java, library names or an address for C++."""
    made = event(platform=platform)
    frames = [
        {"platform": "java", "module": "expo.modules.Camera$open$1", "function": "invoke", "filename": "Camera.kt"},
        {"platform": "java", "filename": "libscan.so", "absPath": "libscan.so", "function": "0x1a2b"},
    ]
    put(made, "entries.0.data.values.0.stacktrace.frames", frames)
    put(made, "entries.0.data.values.0.mechanism.type", "tombstone")
    put(made, "culprit", "expo.modules.Camera$open$1 in invoke")
    assert report_fields.problems(made, "app") == []


ERROR, FRAME = "entries.0.data.values.0", "entries.0.data.values.0.stacktrace.frames.0"
ERROR_NAME, FRAME_NAME = "entries.exception.values", "entries.exception.values.stacktrace.frames"


@pytest.mark.parametrize(
    ("path", "value", "told"),
    [
        ("user.id", "x", "user: id"),
        ("user.email", "x", "user: email"),
        ("user.username", "x", "user: username"),
        ("user.geo", {"city": "x"}, "user: geo"),
        ("contexts.device.name", "x", "contexts.device: name"),
        ("contexts.device.timezone", "x", "contexts.device: timezone"),
        ("contexts.culture", {"locale": "x"}, "contexts: culture"),
        ("contexts.trace", {"trace_id": "x"}, "contexts: trace"),
        ("context", {"install": "x"}, "context"),
        ("packages", {"x": "1"}, "packages"),
        ("userReport", {"email": "x"}, "userReport"),
        ("errors", [{"value": "x"}], "errors"),
        (f"{FRAME}.vars", {"key": "x"}, f"{FRAME_NAME}: vars"),
        (f"{FRAME}.context", [[12, "x"]], f"{FRAME_NAME}: context"),
        (f"{FRAME}.pre_context", ["x"], f"{FRAME_NAME}: pre_context"),
        (f"{FRAME}.filename", "/data/user/x.js", f"{FRAME_NAME}.filename: not in the expected form"),
        (f"{FRAME}.absPath", "/index.bundle?key=x", f"{FRAME_NAME}.absPath: not in the expected form"),
        (f"{FRAME}.lineNo", "x", f"{FRAME_NAME}.lineNo: not in the expected form"),
        (f"{FRAME}.function", "bob@example.com", f"{FRAME_NAME}.function: not in the expected form"),
        (f"{ERROR}.raw_stacktrace", {"frames": [1]}, f"{ERROR_NAME}: raw_stacktrace"),
        (f"{ERROR}.value", "ArtLens app test, key=x", f"{ERROR_NAME}.value: not in the expected form"),
        ("metadata.value", "x", "metadata.value: not in the expected form"),
        ("contexts.os.version", "198.51.100.7", "contexts.os.version: not in the expected form"),
        ("contexts.device.model", "0123456789abcdef0123", "contexts.device.model: not in the expected form"),
        ("contexts.device", ["x"], "contexts.device: not in the expected form"),
        ("tags.0", {"key": "server_name", "value": "x"}, "tags: server_name"),
        ("tags.0", {"key": "user.id", "value": "x"}, "tags: user.id"),
    ],
)
def test_a_field_that_is_never_sent_fails(path, value, told):
    made = event()
    put(made, path, value)
    assert report_fields.problems(made, "app") == [told]


@pytest.mark.parametrize("kind", ["breadcrumbs", "request"])
def test_a_whole_part_that_the_app_never_sends_fails(kind):
    made = event()
    made["entries"].append({"type": kind, "data": {"values": [HOSTILE]}})
    assert report_fields.problems(made, "app") == [f"entries: {kind}"]


@pytest.mark.parametrize(
    ("field", "value", "told"),
    [
        ("headers", [["Accept", "x"]], "entries.request: headers"),
        ("cookies", "x=1", "entries.request: cookies"),
        ("query", [["q", "x"]], "entries.request: query"),
        ("url", "/scan?key=x", "entries.request.url: not in the expected form"),
    ],
)
def test_the_website_may_send_only_the_path_of_a_request(field, value, told):
    made = event("website")
    put(made, f"entries.1.data.{field}", value)
    assert report_fields.problems(made, "website") == [told]


@pytest.mark.parametrize("address", ["203.0.113.0", "2001:db8:1:2::", None])
def test_a_shortened_or_missing_address_passes(address):
    assert report_fields.problems(event(user={"ip_address": address}), "app") == []


@pytest.mark.parametrize(
    "address", ["203.0.113.7", "2001:db8:1:2::7", "::ffff:203.0.113.7", "203.0.113.0, 198.51.100.7", 7, 0, HOSTILE]
)
def test_a_full_or_unknown_address_fails(address):
    found = report_fields.problems(event(user={"ip_address": address}), "app")
    assert found == ["user.ip_address: not a shortened address"]


def deep(levels=100_000):
    made = "x"
    for _ in range(levels):
        made = [made]
    return made


@pytest.mark.parametrize(
    "made",
    [
        None,
        [],
        "x",
        {},
        event(entries=[]),
        event(entries=None),
        event(entries={"exception": 1}),
        event(entries=event()["entries"] * 2),
        event(entries=[{"type": "exception", "data": {"values": []}}]),
        event(entries=[{"type": "exception", "data": {"values": [{"type": "Error", "value": ""}]}}]),
        event(entries=[{"type": ["x"], "data": 1}]),
        event(tags=[{"key": "device", "value": "x"}] * 201),
        event(tags="x"),
        event(tags=[{"key": "device", "value": "x", "more": "x"}]),
        event(new_in_glitchtip="x"),
        *({key: value for key, value in event().items() if key != gone} for gone in ("user", "contexts", "tags")),
    ],
)
def test_an_event_in_an_unknown_shape_is_never_a_pass(made):
    with pytest.raises(report_fields.Unreadable):
        report_fields.problems(made, "app")


def test_too_many_or_deeply_nested_items_fail():
    for path, value in ((f"{ERROR}.stacktrace.frames", [{}] * 201), ("contexts.device.model", deep())):
        made = event()
        put(made, path, value)
        assert len(report_fields.problems(made, "app")) == 1


# --- the run ---


def issue(number=7, platform="react-native", title="Error: ArtLens app test", seen="2026-12-31T12:00:00Z"):
    return {"id": str(number), "title": title, "project": {"platform": platform}, "lastSeen": seen}


@pytest.fixture
def run(monkeypatch, capsys, tmp_path):
    """Run the check against canned answers; gives the exit code, everything made public, and the addresses asked."""

    def go(issues, newest, part="app", token="t0ken"):  # noqa: S107 - not a real token
        asked = []

        def open_(_self, request, timeout):
            asked.append((request.method, request.full_url))
            answer = newest if "/events/latest/" in request.full_url else issues
            if isinstance(answer, Exception):
                raise answer
            return Reply(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

        monkeypatch.setattr(sync.urllib.request.OpenerDirector, "open", open_)
        monkeypatch.setattr(sync, "Sync", None)  # the hourly work never runs with a check
        summary = tmp_path / "summary.md"
        summary.write_text("")
        for name, value in (("GLITCHTIP_TOKEN", token), ("CHECK_FIELDS", part), ("GITHUB_STEP_SUMMARY", str(summary))):
            monkeypatch.setenv(name, value)
        code = sync.main()
        log = capsys.readouterr()
        assert not log.err and summary.read_text() in log.out
        return code, log.out, asked

    return go


@pytest.mark.parametrize("part", ["app", "website"])
def test_the_newest_test_error_of_the_part_is_checked_even_when_resolved(run, part):
    platform, text, _ = report_fields.PARTS[part]
    issues = [
        issue(1, platform, f"Error: {text}", "2026-12-30T12:00:00Z"),
        issue(2, platform, f"Error: {text}"),
        issue(3, "python", f"Error: {text}", "2027-01-01T12:00:00Z"),
        issue(4, platform, f"Error: {text} and more", "2027-01-01T12:00:00Z"),
    ]
    code, out, asked = run(issues, event(part), part)
    assert code == 0 and f"Field check, {part}: pass" in out and "::error::" not in out
    assert "is%3A" not in asked[0][1]  # no status, so resolved ones are found too
    assert asked[1] == ("GET", "https://app.glitchtip.com/api/0/organizations/art-lens/issues/2/events/latest/")


def test_a_failed_check_names_the_field_and_fails_the_run(run):
    code, out, _ = run([issue()], event(user={"ip_address": "198.51.100.7"}))
    assert code == 1 and "Field check, app: fail" in out and "- user.ip_address: not a shortened address" in out
    assert "198.51" not in out


def places(made, path=()):
    """Every place in an event, to put something hostile there."""
    for key, value in made.items() if isinstance(made, dict) else enumerate(made):
        yield (*path, key)
        if isinstance(value, dict | list):
            yield from places(value, (*path, key))


def test_nothing_from_a_hostile_event_is_printed(run):
    clean = event()
    for path in places(clean):
        for key, value in ((path[-1], HOSTILE), (HOSTILE, HOSTILE), (path[-1], {HOSTILE: HOSTILE}), (HOSTILE, [1])):
            made = copy.deepcopy(clean)
            parent = made
            for step in path[:-1]:
                parent = parent[step]
            if isinstance(parent, dict):
                parent[key] = value
            else:
                parent[path[-1]] = {key: value}
            code, out, _ = run([issue()], made)
            assert code == 1, path
            assert not any(part in out for part in ("set-output", "evil", "script", "bob", "198.51", "#")), path


@pytest.mark.parametrize(
    ("issues", "newest", "why"),
    [
        ([], None, "no test error of this part"),
        ([issue(title="Error: something else")], None, "no test error of this part"),
        ([issue(platform="javascript")], None, "no test error of this part"),
        ([issue()], http_error(404), "has no event any more"),
        ([issue()], http_error(500), "GlitchTip answered 500"),
        ([issue()], sync.urllib.error.URLError("t0ken"), "could not be read: URLError"),
        ([issue()], b"<html>evil", "could not be read: JSONDecodeError"),
        ([issue()], b"[" * 200_000, "could not be read: "),
        ([issue()], {"detail": "evil"}, "not in the form this check knows"),
        ([{"evil": 1}], None, "not in the form this check knows"),
        ({"evil": 1}, None, "not in the form this check knows"),
        (http_error(403), None, "check GLITCHTIP_TOKEN and its scopes"),
        (http_error(404), None, "no organization art-lens"),
        (TimeoutError(), None, "could not be read: TimeoutError"),
    ],
)
def test_what_cannot_be_read_is_not_checked_and_never_a_pass(run, issues, newest, why):
    code, out, _ = run(issues, newest)
    assert code == 1 and "Field check, app: not checked" in out and why in out
    assert "evil" not in out and "t0ken" not in out


def test_an_answer_that_is_too_long_is_not_checked(run, monkeypatch):
    monkeypatch.setattr(sync, "MAX_BYTES", 300)
    monkeypatch.setattr(Reply, "read", lambda self, size=-1: self.body[:size])
    code, out, _ = run([issue()], event())
    assert code == 1 and "not checked" in out


@pytest.mark.parametrize(("part", "token"), [("app", ""), ("evil", "t0ken")])
def test_without_a_token_or_with_an_unknown_part_nothing_is_asked(run, part, token):
    code, out, asked = run([issue()], event(), part, token)
    assert code == 1 and "not checked" in out and not asked and "evil" not in out


@pytest.mark.parametrize("value", ["", "none"])
def test_the_hourly_run_does_not_check_fields(monkeypatch, value):
    monkeypatch.setenv("CHECK_FIELDS", value)
    monkeypatch.setenv("GLITCHTIP_TOKEN", "t0ken")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(sync, "report_check", None)
    monkeypatch.setattr(sync.Sync, "run", lambda _self: {"waiting": 0, "server_waiting": 0, "failed": 0})
    assert sync.main() == 0


def test_the_workflow_offers_the_parts_and_checks_none_by_itself():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    choice = workflow[True]["workflow_dispatch"]["inputs"]["check_fields"]
    assert choice["type"] == "choice" and choice["default"] == "none"
    assert choice["options"] == ["none", *report_fields.PARTS]
    step = workflow["jobs"]["sync"]["steps"][-1]
    assert step["env"]["CHECK_FIELDS"] == "${{ inputs.check_fields }}" and "inputs" not in step["run"]
